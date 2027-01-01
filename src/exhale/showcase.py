"""The demo page: four workflows, one example each, run through the real code.

    question   a how-to ticket: Claude answers it, and the workflow sends the reply
    refund     a double charge: Claude prepares the refund, and the support lead approves it
    crisis     a message that may be from someone in crisis: no model reads it, a person replies
    feedback   a week of check-ins: Claude groups them by topic, and the editor approves the report

`build` returns the facts the page shows. The page is filled in when the site is built, so it opens
at once and needs no server or API key. If a run doesn't tell the story the page tells (for example,
a model sent a refund to the wrong place), `build` raises, and the site is not published.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from . import DATA_DIR, ROOT
from .llm import OfflineBackend
from .policy import agent_policy
from .replay import CASSETTE, ReplayBackend
from .runtime import Runtime
from .skills.pii_redact import restore
from .workflows import support_triage, weekly_insights

TICKETS = {"question": "T-1001", "refund": "T-1027", "crisis": "T-1004"}
# One line from each prompt, shown on the page. `build` checks that the prompt still says it.
INSTRUCTION = {
    "support": "Search the help center with kb.search before answering a how-to or settings question, and base the answer on the article.",
    "ops": "You cannot move money or delete anything. A person approves every refund and deletion.",
    "insights": "Every quote must be copied verbatim from the answer it cites. Do not paraphrase inside a quote.",
}
# Plain names for the tools each agent may use. A tool that is missing here fails the build.
TOOL = {"kb.search": "search the help center", "reply.draft": "write a reply", "handoff.ops": "pass on a refund or deletion request",
        "billing.lookup": "look up the bill", "refund.draft": "prepare a refund", "account_deletion.schedule": "prepare an account deletion",
        "checkins.read_redacted": "read feedback with personal data hidden", "themes.draft": "draft a list of topics"}
WORKFLOW_ONLY = {"reply.send_routine", "queue.handoff"}   # steps the workflow takes; never offered to the model


def _load(name: str) -> list[dict]:
    return [json.loads(line) for line in (DATA_DIR / name).read_text().splitlines() if line.strip()]


def _claude(agent: str) -> dict:
    pol = agent_policy(agent)
    prompt = (ROOT / pol.raw["prompt"]).read_text()
    if INSTRUCTION[agent] not in prompt:
        raise ValueError(f"{pol.raw['prompt']} no longer contains the line the demo quotes")
    return {"instruction": INSTRUCTION[agent], "prompt": pol.raw["prompt"],
            "can": [TOOL[t] for t in pol.raw["tools"] if t not in WORKFLOW_ONLY]}


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(f"the run does not match the demo page: {what}")


def build(backend=None, audit_path: Path | None = None) -> dict:
    be = backend or demo_backend()
    rt = Runtime(backend=be, audit_path=audit_path or Path(tempfile.mkdtemp(prefix="exhale-demo-")) / "audit.jsonl")
    tickets = {t["id"]: t for t in _load("tickets_monday.jsonl")}
    out = {}
    for name, tid in TICKETS.items():
        t = tickets[tid]
        o = support_triage.triage(t, rt)
        # Claude saw tokens such as [SIBLING_1]. The customer sees the real (made-up) name.
        o.reply = o.reply and restore(o.reply, rt.redactor.redact(t["body"]).vault)
        out[name] = {"message": t["body"], "hidden": len(o.audit["redaction_tokens"]), "flags": o.safety_flags, "approver": o.owner}
        if name == "question":
            _need(o.route == "auto_sent" and bool(o.reply), "the routine question was not answered and sent")
            _need(bool(o.notice), "the customer was not told that AI wrote the reply")
            out[name] |= {"reply": o.reply, "notice": o.notice, "claude": _claude("support")}
        elif name == "refund":
            d = next((d for d in o.ops_drafts if d["kind"] == "refund"), None)
            _need(d is not None and o.owner == "support_lead" and bool(o.approval_ids), "no refund is waiting for the support lead")
            bill = next((s["detail"] for s in o.steps if s["tool"] == "billing.lookup"), "")
            _need("Charges: " in bill, "the support lead can't see the billing record")
            out[name] |= {"bill": bill.split("Charges: ", 1)[1].rstrip("."), "amount": f"{float(d['amount_usd']):.2f}", "reason": d["text"], "reply": o.reply, "notice": o.notice, "claude": _claude("ops")}
        else:
            _need(o.route == "safety_gate" and not o.steps and bool(o.resources), "the crisis message did not stop before the model")
            out[name] |= {"resources": o.resources}
    rows = _load("checkins_week.jsonl")
    b = weekly_insights.run(rows, rt)
    _need(bool(b.themes) and b.approval is not None, "no feedback report is waiting for the editor")
    out["feedback"] = {"count": len(rows), "approver": b.approval.approver, "claude": _claude("insights"),
                       "topics": [{"title": t["title"], "count": t["count"], "quote": t["quotes"][0]["text"] if t["quotes"] else ""}
                                  for t in b.themes]}
    misses = getattr(be, "misses", 0)
    _need(misses == 0, f"{misses} answers are missing from the recording; record it again")
    meta = getattr(be, "meta", {})
    out["source"] = {"claude": be.name in ("claude", "replay"), "model": meta.get("model"), "recorded": meta.get("recorded"),
                     "session": meta.get("backend") == "claude-code"}   # written in a Claude Code session, not through the API
    return out


def demo_backend():
    """The recorded Claude run if there is one, else the offline stand-in."""
    return ReplayBackend(CASSETTE) if CASSETTE.exists() else OfflineBackend()


def page() -> str:
    data = json.dumps(build(), ensure_ascii=False).replace("<", "\\u003c")
    html = (ROOT / "site_src" / "demo.html").read_text()
    assert html.count("__DEMO_DATA__") == 1
    return html.replace("__DEMO_DATA__", data)
