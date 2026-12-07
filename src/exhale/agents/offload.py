"""Offload agent: a caregiver's messy brain dump becomes handled work.

Steps (each one visible in the audit record):
  kill switch -> pii-redact -> safety-screen (input)
  -> agent loop: the model calls tools, and the policy guard checks every call
     (allowlist, schema, PII, invented tokens, safety, gates) -> audit
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..audit import AuditRecord
from ..gates import Approval
from ..llm import ModelRefused
from ..policy import agent_policy, safety_policy
from ..runtime import SKILL_VERSIONS, Runtime
from ..loop import run_loop
from ..schemas import OffloadPlan
from ..skills.pii_redact import restore
from ..skills.safety_screen import screen
from ..tools import TOOL_KIND, Workspace


@dataclass
class OffloadResult:
    status: str                                  # done | blocked | handed_off
    redacted_input: str
    plan: OffloadPlan | None = None
    approvals: list[Approval] = field(default_factory=list)
    safety_flags: list[str] = field(default_factory=list)
    resources: list[str] = field(default_factory=list)
    minutes_saved: float = 0.0
    review_minutes: float = 0.0
    caregiver_view: str = ""                     # tokens restored; shown only to the caregiver
    steps: list[dict] = field(default_factory=list)  # every tool call the model made, and what the guard decided
    turns: int = 0
    audit: dict | None = None


def run(transcript: str, rt: Runtime) -> OffloadResult:
    pol = agent_policy("offload")
    rec = AuditRecord(agent=pol.name, action="offload.run", agent_version=pol.version,
                      prompt_sha=pol.prompt_sha, skills=SKILL_VERSIONS, model=rt.model_label(pol.model),
                      backend=rt.backend.name)

    # 1. Kill switch
    if not pol.enabled:
        rec.decision, rec.notes = "handed_off", "kill switch off; routed to human queue"
        return OffloadResult(status="handed_off", redacted_input="", audit=rt.audit.append(rec))

    # 2. Redact before anything else sees the text
    red = rt.redactor.redact(transcript)
    rec.redaction_tokens = red.tokens
    rec.tools_called.append("skill:pii-redact")

    # 3. Safety screen on the way in
    scr = screen(red.text)
    rec.tools_called.append("skill:safety-screen")
    rec.safety_flags = scr.flags
    res = OffloadResult(status="done", redacted_input=red.text, safety_flags=scr.flags)
    rules = pol.raw["safety"]
    if any(f in rules["block_on"] for f in scr.flags):
        if "crisis" in scr.flags:
            res.resources = safety_policy()["crisis_resources"]
        res.approvals.append(rt.queue.request("safety", "safety.review", f"Offload input flagged: {scr.flags}", agent=pol.name))
        res.status = "blocked"
        rec.gate, rec.decision, rec.approver = "safety", "blocked", "support_lead"
        res.audit = rt.audit.append(rec)
        return res
    if any(f in rules["notify_on"] for f in scr.flags):
        res.approvals.append(rt.queue.request("safety", "safety.follow_up", f"Caregiver dump flagged {scr.flags}; logistics still offloaded", agent=pol.name))

    # 4. The agent loop: the model chooses tools; the policy guard checks every call it makes.
    payload = pol.minimize({"redacted_transcript": red.text, "entity_roles": red.tokens, "vault": red.vault})
    user = f"Known people and places (tokens): {', '.join(payload['entity_roles'])}\n\nTRANSCRIPT:\n{payload['redacted_transcript']}"
    ws = Workspace(roles=rt.roles)
    price = pol.raw["grocery_price_estimate_usd"]

    def on_gate(gate: str, tool: str, args) -> Approval:
        if tool == "grocery_cart.draft":
            scope = "[PARENT_1]" if args.household == "parent" else "[CAREGIVER]"
            return rt.queue.request(gate, tool, f"Cart for {scope}: " + ", ".join(args.items),
                                    amount_usd=price * len(args.items), scope_hint=scope, agent=pol.name)
        return rt.queue.request(gate, tool, args.text, scope_hint=getattr(args, "who", "") or "", agent=pol.name)

    try:
        loop = run_loop(rt, pol, user, ws, allowed_tokens=set(red.tokens), on_gate=on_gate)
    except ModelRefused as e:
        res.status = "handed_off"
        rec.decision, rec.notes = "handed_off", str(e)
        res.audit = rt.audit.append(rec)
        return res
    rec.tools_called.append(f"model:{rec.model}")
    rec.tools_called += list(dict.fromkeys(loop.executed))
    rec.denied_tools = loop.denied
    rec.loop_turns = loop.turns
    res.steps = [s.as_dict() for s in loop.steps]
    res.turns = loop.turns
    res.approvals += loop.approvals

    # 5. The closing line is screened too; if it slips into advice, use a safe default.
    note = loop.final_text.strip() or "Got it. Everything is written down, and nothing will be sent without you."
    if screen(note).flagged:
        note, rec.notes = "Got it. It's all written down.", rec.notes + "closing line replaced by safety-screen; "
    plan = OffloadPlan(items=ws.items, gentle_note=note)
    res.plan = plan
    if loop.status == "handed_off":
        res.status = "handed_off"
        res.approvals.append(rt.queue.request("safety", "offload.review", loop.reason, agent=pol.name))

    # 6. Net-time-saved estimate: one baseline per handled item, one cart per household
    base = pol.raw["baseline_minutes"]
    per_review = pol.raw["review_minutes_per_gated_item"]
    for s_ in loop.steps:
        kind = TOOL_KIND.get(s_.tool)
        if kind and s_.decision != "denied":
            res.minutes_saved += base[kind]
    res.review_minutes = per_review * sum(1 for a in res.approvals if a.status == "pending")

    gated = [a for a in res.approvals if a.status == "pending"]
    rec.gate = ",".join(sorted({a.gate for a in gated})) or None
    rec.decision = "handed_off" if res.status == "handed_off" else ("pending" if gated else "auto")
    rec.approver = ",".join(sorted({a.approver for a in gated})) or None
    rec.minutes_saved_est, rec.review_minutes_est = res.minutes_saved, res.review_minutes
    rec.notes += (f"{len(plan.items)} items in {loop.turns} turns; {len(gated)} waiting for a person"
                  + (f"; refused: {', '.join(loop.denied)}" if loop.denied else ""))
    res.audit = rt.audit.append(rec)

    # 7. Caregiver view: the only place real values come back
    lines = [f"- [{i.kind}] {i.text}" + (f" ({i.when})" if i.when else "") for i in plan.items]
    res.caregiver_view = restore("\n".join(lines + ["", plan.gentle_note]), red.vault)
    return res
