"""Human approval queue. Gated actions wait here; nothing executes until a person decides."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from .policy import gates as gate_defs, standing_approvals


@dataclass
class Approval:
    gate: str
    approver: str
    action: str
    summary: str               # redacted text only
    payload: dict = field(default_factory=dict)
    status: str = "pending"    # pending | approved | rejected | auto_standing
    standing_approval: str | None = None
    id: str = field(default_factory=lambda: "A-" + uuid.uuid4().hex[:6])


class ApprovalQueue:
    def __init__(self):
        self.items: list[Approval] = []

    def request(self, gate: str, action: str, summary: str, payload: dict | None = None,
                amount_usd: float | None = None, scope_hint: str = "") -> Approval:
        defs = gate_defs()
        if gate not in defs:
            raise KeyError(f"unknown gate '{gate}'")
        item = Approval(gate=gate, approver=defs[gate]["approver"], action=action,
                        summary=summary, payload=payload or {})
        sa = self._standing(action, amount_usd, scope_hint)
        if sa:
            item.status = "auto_standing"
            item.standing_approval = sa["id"]
        self.items.append(item)
        return item

    @staticmethod
    def _standing(action: str, amount_usd: float | None, scope_hint: str) -> dict | None:
        for sa in standing_approvals():
            if sa["action"] != action:
                continue
            if "max_amount_usd" in sa and (amount_usd is None or amount_usd > sa["max_amount_usd"]):
                continue
            # scope must mention the same role token (e.g. [PARENT_1])
            tokens = [t for t in ("[PARENT_1]", "[SIBLING_1]") if t in sa["scope"]]
            if tokens and not any(t in scope_hint for t in tokens):
                continue
            return sa
        return None

    def decide(self, approval_id: str, approver: str, approve: bool) -> Approval:
        item = next(i for i in self.items if i.id == approval_id)
        if approver != item.approver:
            raise PermissionError(f"{approver} cannot approve gate '{item.gate}' (needs {item.approver})")
        item.status = "approved" if approve else "rejected"
        return item

    def pending(self) -> list[Approval]:
        return [i for i in self.items if i.status == "pending"]
