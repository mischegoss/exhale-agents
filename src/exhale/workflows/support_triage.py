"""Support triage workflow: a fixed sequence, not an agent.

ticket in -> pii-redact (skill) -> safety-screen (skill) -> flagged? a person
  -> Support agent (tool loop: help center, draft reply, hand off)
  -> refunds and deletions: Ops agent (tool loop: billing lookup, drafts) -> account_changes gate
  -> routine categories are sent; everything else waits for its named owner -> audit.

The workflow is the fixed sequence and the policy decisions. The agents choose tools inside
their step, but never what happens next: that is decided here, by policy.

Agents do the routine work; a named person owns every exception.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..audit import AuditRecord
from ..llm import ModelRefused
from ..policy import agent_policy, safety_policy
from ..runtime import SKILL_VERSIONS, Runtime
from ..skills.safety_screen import screen
from ..agents import ops, support

# Added to every reply an agent wrote, by the workflow and not by the agent, so it can't be left out.
AI_NOTICE = "AI wrote this answer. To talk to a person, reply PERSON."
CATEGORY_TO_ACTION = {"billing_refund": "refund", "account_deletion": "account_deletion", "bug": "bug_report"}


@dataclass
class TriageOutcome:
    ticket_id: str
    route: str                         # auto_sent | owner_review | safety_gate | human_queue
    owner: str | None = None
    category: str | None = None
    safety_flags: list[str] = field(default_factory=list)
    reply: str | None = None           # redacted; detokenized only when shown to that customer
    notice: str | None = None          # tells the customer that AI wrote the reply
    resources: list[str] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)      # every tool call, tagged with the agent
    ops_drafts: list[dict] = field(default_factory=list)  # refund or deletion prepared for a person
    approval_ids: list[str] = field(default_factory=list)  # what waits for a person, in the approval queue
    minutes_saved: float = 0.0
    review_minutes: float = 0.0
    audit: dict | None = None


def triage(ticket: dict, rt: Runtime) -> TriageOutcome:
    pol = agent_policy("support")
    rec = AuditRecord(agent="support_triage", action="ticket.triage", agent_version=pol.version,
                      prompt_sha=pol.prompt_sha, skills=SKILL_VERSIONS, model=rt.model_label(pol.model),
                      backend=rt.backend.name, notes=f"ticket {ticket['id']}")
    out = TriageOutcome(ticket_id=ticket["id"], route="human_queue")

    if not pol.enabled:
        rec.decision, rec.approver = "handed_off", "support_lead"
        out.owner = "support_lead"
        out.audit = rt.audit.append(rec)
        return out

    # 1. Redact (the sender address is never passed on)
    subj = rt.redactor.redact(ticket.get("subject", ""))
    body = rt.redactor.redact(ticket["body"])
    rec.redaction_tokens = sorted(set(subj.tokens) | set(body.tokens))
    rec.tools_called += ["skill:pii-redact", "skill:safety-screen"]

    # 2. Screen before any model sees it
    scr = screen(subj.text + "\n" + body.text)
    out.safety_flags = rec.safety_flags = scr.flags
    if scr.flagged:
        sp = safety_policy()
        cat = sp["categories"][scr.top]
        out.route = "safety_gate" if cat["route"] == "safety_gate" else "human_queue"
        if cat.get("show_resources"):
            out.resources = sp["crisis_resources"]
        gate = "safety" if out.route == "safety_gate" else None
        out.owner = "support_lead"
        if gate:
            rt.queue.request(gate, "safety.review", f"Ticket {ticket['id']} flagged {scr.flags}", agent="support")
        rec.gate, rec.decision, rec.approver = gate, "blocked", "support_lead"
        rec.tools_called.append("queue.handoff")
        out.audit = rt.audit.append(rec)
        return out

    # A customer who asks for a person gets one. No model reads the message.
    if body.text.strip().strip(".!\"'").upper() == "PERSON":
        out.owner = "support_lead"
        rec.decision, rec.approver = "handed_off", "support_lead"
        rec.tools_called.append("queue.handoff")
        out.audit = rt.audit.append(rec)
        return out

    # 3. Support agent: chooses its tools inside this step
    toks = set(subj.tokens) | set(body.tokens)
    try:
        sr = support.run(ticket["id"], subj.text, body.text, rt, toks)
    except ModelRefused as e:
        rec.decision, rec.approver, rec.notes = "handed_off", "support_lead", f"{rec.notes}; {e}"
        out.owner = "support_lead"
        out.audit = rt.audit.append(rec)
        return out
    d = sr.draft
    rec.tools_called += [f"model:{rec.model}"] + list(dict.fromkeys(s_["tool"] for s_ in sr.steps if s_["decision"] != "denied"))
    rec.denied_tools, rec.loop_turns = sr.denied, sr.turns
    out.steps = [{**s_, "agent": "support"} for s_ in sr.steps]
    out.category, out.reply = d.category, d.reply
    base, review = pol.raw["baseline_minutes"], pol.raw["review_minutes"]

    # 4. Route by policy, not by the agent
    if d.category in pol.raw["auto_send_categories"]:
        pol.require_tool("reply.send_routine")
        rec.tools_called.append("reply.send_routine")
        out.route, rec.decision = "auto_sent", "auto"
        out.minutes_saved = base["routine_ticket"]
    elif d.category in ("billing_refund", "account_deletion") or sr.ops_reason:
        o = ops.run(ticket["id"], body.text, sr.ops_reason or d.category.replace("_", " "), rt, toks)
        out.steps += [{**s_, "agent": "ops"} for s_ in o.steps]
        out.ops_drafts = o.drafts
        out.reply = o.reply or out.reply
        pending = [a for a in o.approvals if a.status == "pending"]
        out.approval_ids = [a.id for a in pending]
        out.route, out.owner = "owner_review", pending[0].approver if pending else "support_lead"
        rec.gate, rec.decision, rec.approver = "account_changes", "pending", out.owner
        rec.tools_called.append("handoff.ops")
        out.minutes_saved, out.review_minutes = o.minutes_saved, o.review_minutes
    else:
        action = CATEGORY_TO_ACTION.get(d.category)
        gate = pol.needs_approval(action) if action else None
        if gate:
            a = rt.queue.request(gate, action, f"Ticket {ticket['id']}: {d.category}", agent="support")
            out.approval_ids = [a.id]
            out.route, out.owner = "owner_review", a.approver
            rec.gate, rec.decision, rec.approver = gate, "pending", a.approver
        else:
            out.route, out.owner = "human_queue", "support_lead"
            rec.decision, rec.approver = "handed_off", "support_lead"
        rec.tools_called.append("queue.handoff")
        out.minutes_saved, out.review_minutes = base["exception_ticket"], review["exception_ticket"]
    if any(s_["tool"] == "reply.draft" and s_["decision"] != "denied" for s_ in out.steps):
        out.notice = AI_NOTICE
    rec.minutes_saved_est, rec.review_minutes_est = out.minutes_saved, out.review_minutes
    out.audit = rt.audit.append(rec)
    return out


def run(tickets: list[dict], rt: Runtime) -> list[TriageOutcome]:
    return [triage(t, rt) for t in tickets]
