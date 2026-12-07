"""Ops agent: prepares refunds, cancellations and deletions so a person approves them in seconds.

Called by the support triage workflow when the Support agent hands a ticket over. It looks up the
billing record, drafts the refund or deletion with the evidence, and drafts the customer reply.
It can never move money or delete data: refund.issue and account.delete_now are not on its
allowlist, and both drafts wait at the account_changes gate for the support lead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import yaml

from .. import DATA_DIR
from ..audit import AuditRecord
from ..gates import Approval
from ..loop import run_loop
from ..policy import agent_policy
from ..runtime import SKILL_VERSIONS, Runtime
from ..tools import Workspace


@lru_cache(maxsize=1)
def billing_records() -> dict:
    return yaml.safe_load((DATA_DIR / "billing.yaml").read_text())["accounts"]


@dataclass
class OpsResult:
    status: str                                   # prepared | handed_off
    approvals: list[Approval] = field(default_factory=list)
    drafts: list[dict] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    reply: str | None = None
    minutes_saved: float = 0.0
    review_minutes: float = 0.0
    audit: dict | None = None


def run(ticket_id: str, redacted_body: str, reason: str, rt: Runtime, allowed_tokens: set[str]) -> OpsResult:
    pol = agent_policy("ops")
    rec = AuditRecord(agent=pol.name, action="case.prepare", agent_version=pol.version, prompt_sha=pol.prompt_sha,
                      skills=SKILL_VERSIONS, model=rt.model_label(pol.model), backend=rt.backend.name,
                      notes=f"ticket {ticket_id}: {reason}")
    res = OpsResult(status="prepared")
    if not pol.enabled:
        rec.decision, rec.approver = "handed_off", "support_lead"
        res.status, res.audit = "handed_off", rt.audit.append(rec)
        return res
    payload = pol.minimize({"ticket_id": ticket_id, "redacted_body": redacted_body, "reason": reason})
    user = f"Ticket {payload['ticket_id']} (handed over by Support: {payload['reason']})\n\n{payload['redacted_body']}"
    ws = Workspace(roles=rt.roles, billing=billing_records())
    limit = pol.raw["limits"]["max_refund_usd"]

    def on_gate(gate: str, tool: str, args) -> Approval:
        if tool == "refund.draft":
            flag = " (over the limit)" if args.amount_usd > limit else ""
            return rt.queue.request(gate, tool, f"Ticket {ticket_id}: refund ${args.amount_usd:.2f}{flag}. {args.reason}",
                                    amount_usd=args.amount_usd, agent=pol.name)
        return rt.queue.request(gate, tool, f"Ticket {ticket_id}: delete account after {args.after_days} days. {args.reason}",
                                agent=pol.name)

    loop = run_loop(rt, pol, user, ws, allowed_tokens=allowed_tokens, on_gate=on_gate)
    rec.tools_called += [f"model:{rec.model}"] + list(dict.fromkeys(loop.executed))
    rec.denied_tools, rec.loop_turns = loop.denied, loop.turns
    res.steps, res.approvals = [s.as_dict() for s in loop.steps], loop.approvals
    res.drafts = [d for d in ws.drafts if d["kind"] != "reply"]
    res.reply = next((d["text"] for d in reversed(ws.drafts) if d["kind"] == "reply"), None)
    if loop.status == "handed_off" or not res.approvals:
        res.status = "handed_off"
        res.approvals.append(rt.queue.request("account_changes", "ops.review", f"Ticket {ticket_id}: {loop.reason or 'nothing prepared'}", agent=pol.name))
    res.minutes_saved = pol.raw["baseline_minutes"]["case"]
    res.review_minutes = pol.raw["review_minutes"]["case"]
    gated = [a for a in res.approvals if a.status == "pending"]
    rec.gate = ",".join(sorted({a.gate for a in gated})) or None
    rec.decision = "handed_off" if res.status == "handed_off" else "pending"
    rec.approver = ",".join(sorted({a.approver for a in gated})) or None
    rec.minutes_saved_est, rec.review_minutes_est = res.minutes_saved, res.review_minutes
    res.audit = rt.audit.append(rec)
    return res
