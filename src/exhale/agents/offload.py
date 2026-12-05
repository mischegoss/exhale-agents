"""Offload agent: a caregiver's messy brain dump becomes handled work.

Steps (each one visible in the audit record):
  kill switch -> pii-redact -> safety-screen (input) -> model -> output checks
  -> policy: tool allowlist + gates -> audit
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..audit import AuditRecord
from ..gates import Approval
from ..llm import ModelRefused
from ..policy import agent_policy, safety_policy
from ..runtime import SKILL_VERSIONS, Runtime
from ..schemas import OffloadItem, OffloadPlan
from ..skills.pii_redact import TOKEN_RE, restore
from ..skills.safety_screen import screen

KIND_TO_ACTION = {
    "task": "tasks.create",
    "reminder": "reminders.create",
    "call_script": "call_script.draft",
    "grocery_item": "grocery_cart.draft",
    "family_note": "care_circle.draft_message",
}
KIND_TO_BASELINE = {"task": "task", "reminder": "reminder", "call_script": "call_script",
                    "grocery_item": "grocery_cart", "family_note": "family_note"}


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
        res.approvals.append(rt.queue.request("safety", "safety.review", f"Offload input flagged: {scr.flags}"))
        res.status = "blocked"
        rec.gate, rec.decision, rec.approver = "safety", "blocked", "support_lead"
        res.audit = rt.audit.append(rec)
        return res
    if any(f in rules["notify_on"] for f in scr.flags):
        res.approvals.append(rt.queue.request("safety", "safety.follow_up", f"Caregiver dump flagged {scr.flags}; logistics still offloaded"))

    # 4. Model call, with only the fields the policy names
    payload = pol.minimize({"redacted_transcript": red.text, "entity_roles": red.tokens, "vault": red.vault})
    user = f"Known people and places (tokens): {', '.join(payload['entity_roles'])}\n\nTRANSCRIPT:\n{payload['redacted_transcript']}"
    try:
        plan = rt.gateway.complete(pol.name, pol.prompt_text, user, OffloadPlan, model=pol.model)
    except ModelRefused as e:
        res.status = "handed_off"
        rec.decision, rec.notes = "handed_off", str(e)
        res.audit = rt.audit.append(rec)
        return res
    rec.tools_called.append(f"model:{rec.model}")

    # 5. Output checks: no invented people, no medical advice slipping out
    allowed = set(red.tokens)
    plan.items = [i for i in plan.items if set(TOKEN_RE.findall(i.text + (i.who or ""))) <= allowed]
    out_scr = screen(" ".join(i.text for i in plan.items) + " " + plan.gentle_note)
    if "medical_advice_request" in out_scr.flags or "crisis" in out_scr.flags:
        plan.items = [i for i in plan.items if not screen(i.text).flagged]
        rec.notes += "output items removed by safety-screen; "
    res.plan = plan

    # 6. Policy: allowlist + gates, then the net-time-saved estimate
    base = pol.raw["baseline_minutes"]
    per_review = pol.raw["review_minutes_per_gated_item"]
    carts: dict[str, list[OffloadItem]] = {}
    for item in plan.items:
        action = KIND_TO_ACTION[item.kind]
        pol.require_tool(action)
        if action not in rec.tools_called:
            rec.tools_called.append(action)
        if item.kind == "grocery_item":
            carts.setdefault(item.household or "caregiver", []).append(item)
            continue
        res.minutes_saved += base[KIND_TO_BASELINE[item.kind]]
        gate = pol.needs_approval(action)
        if gate:
            res.approvals.append(rt.queue.request(gate, action, item.text, scope_hint=(item.who or "")))
    price = pol.raw["grocery_price_estimate_usd"]
    for household, items in carts.items():
        res.minutes_saved += base["grocery_cart"]
        scope = "[PARENT_1]" if household == "parent" else "[CAREGIVER]"
        res.approvals.append(rt.queue.request(
            "purchases", "grocery_cart.draft",
            f"Cart for {scope}: " + ", ".join(i.text for i in items),
            amount_usd=price * len(items), scope_hint=scope))
    res.review_minutes = per_review * sum(1 for a in res.approvals if a.status == "pending")

    gated = [a for a in res.approvals if a.status == "pending"]
    rec.gate = ",".join(sorted({a.gate for a in gated})) or None
    rec.decision = "pending" if gated else "auto"
    rec.approver = ",".join(sorted({a.approver for a in gated})) or None
    rec.minutes_saved_est, rec.review_minutes_est = res.minutes_saved, res.review_minutes
    rec.notes += f"{len(plan.items)} items; {len(gated)} waiting for a person"
    res.audit = rt.audit.append(rec)

    # 7. Caregiver view: the only place real values come back
    lines = [f"- [{i.kind}] {i.text}" + (f" ({i.when})" if i.when else "") for i in plan.items]
    res.caregiver_view = restore("\n".join(lines + ["", plan.gentle_note]), red.vault)
    return res
