"""Monday at Exhale: one morning of the company's work, run through its agents and workflows.

Three lanes, one per person on the team:
  Support  40 tickets -> support triage workflow (Support agent) -> routine answers sent,
           exceptions to their owner
  Ops      refunds and deletions the Support agent handed over -> Ops agent prepares each one
           -> the support lead approves in seconds
  Research a week of check-ins -> weekly insights workflow (Insights agent) -> the editor
           approves a cited brief

`run_monday` returns what the demo page shows: per lane, the work that came in, what the
agents finished, what waits for which person, what was stopped, and the minutes given back.
Everything is tokens only; no raw personal data leaves the runtime.
"""

from __future__ import annotations

import json
from collections import Counter

from . import DATA_DIR
from .runtime import Runtime
from .workflows import support_triage, weekly_insights

LANES = {
    "support": {"title": "Support", "person": "Support lead",
                "workflow": "Support triage", "agents": ["Support agent"], "skills": ["pii-redact", "safety-screen"]},
    "ops": {"title": "Ops", "person": "Support lead (approves money and data)",
            "workflow": "Support triage", "agents": ["Ops agent"], "skills": ["pii-redact"]},
    "research": {"title": "Research", "person": "Editor",
                 "workflow": "Weekly insights", "agents": ["Insights agent"], "skills": ["pii-redact", "safety-screen"]},
}


def _load(name: str) -> list[dict]:
    return [json.loads(l) for l in (DATA_DIR / name).read_text().splitlines() if l.strip()]


def _snippet(rt: Runtime, ticket: dict) -> str:
    text = rt.redactor.redact((ticket.get("subject") or "") + (": " if ticket.get("subject") else "") + ticket["body"]).text
    return text if len(text) <= 110 else text[:107] + "…"


def run_monday(rt: Runtime) -> dict:
    tickets = _load("tickets_monday.jsonl")
    outs = support_triage.run(tickets, rt)
    by_id = {t["id"]: t for t in tickets}

    support_items, ops_items = [], []
    for o in outs:
        item = {"id": o.ticket_id, "text": _snippet(rt, by_id[o.ticket_id]), "route": o.route, "owner": o.owner,
                "category": o.category, "flags": o.safety_flags, "reply": o.reply, "notice": o.notice,
                "steps": [s for s in o.steps if s["agent"] == "support"], "minutes_saved": o.minutes_saved,
                "review_minutes": o.review_minutes, "approval_ids": o.approval_ids}
        support_items.append(item)
        if o.ops_drafts or any(s["agent"] == "ops" for s in o.steps):
            ops_items.append({"id": o.ticket_id, "text": item["text"], "drafts": o.ops_drafts, "reply": o.reply,
                              "steps": [s for s in o.steps if s["agent"] == "ops"], "owner": o.owner,
                              "refused": [s["tool"] for s in o.steps if s["agent"] == "ops" and s["decision"] == "denied"],
                              "approval_ids": o.approval_ids})

    routes = Counter(o.route for o in outs)
    waiting = Counter(o.owner for o in outs if o.route in ("owner_review", "human_queue"))
    ops_ids = {i["id"] for i in ops_items}
    sup_saved = sum(o.minutes_saved for o in outs if o.ticket_id not in ops_ids)
    sup_review = sum(o.review_minutes for o in outs if o.ticket_id not in ops_ids)
    ops_saved = sum(o.minutes_saved for o in outs if o.ticket_id in ops_ids)
    ops_review = sum(o.review_minutes for o in outs if o.ticket_id in ops_ids)

    brief = weekly_insights.run(_load("checkins_week.jsonl"), rt)

    lanes = {
        "support": {**LANES["support"], "came_in": len(outs), "done_by_agents": routes["auto_sent"],
                    "waiting": {k: v for k, v in waiting.items() if k}, "stopped_for_safety": routes["safety_gate"],
                    "minutes_saved": sup_saved, "review_minutes": sup_review, "items": support_items},
        "ops": {**LANES["ops"], "came_in": len(ops_items),
                "done_by_agents": sum(1 for i in ops_items if i["drafts"]),
                "waiting": {"support_lead": len(ops_items)}, "refused_tool_calls": sum(len(i["refused"]) for i in ops_items),
                "minutes_saved": ops_saved, "review_minutes": ops_review, "items": ops_items},
        "research": {**LANES["research"], "came_in": brief.answers, "done_by_agents": len(brief.themes),
                     "waiting": {"editor": 1}, "rejected_by_citation_check": len(brief.rejected),
                     "quarantined": len(brief.quarantined), "followups": len(brief.followups),
                     "minutes_saved": brief.minutes_saved, "review_minutes": brief.review_minutes,
                     "themes": brief.themes, "brief": brief.brief,
                     "approval_ids": [brief.approval.id] if brief.approval else []},
    }
    saved = sum(l["minutes_saved"] for l in lanes.values())
    review = sum(l["review_minutes"] for l in lanes.values())
    return {"lanes": lanes, "minutes_saved": saved, "review_minutes": review,
            "hours_given_back": round((saved - review) / 60, 1),
            "audit": {"records": len(rt.audit.records()), "chain_ok": rt.audit.verify()[0]},
            "backend": rt.backend.name}
