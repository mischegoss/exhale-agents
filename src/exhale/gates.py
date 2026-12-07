"""Human approval queue. Gated actions wait here; nothing executes until a person decides.

Each approval is bound to the exact content the approver saw. `request` stores a hash of the
draft; `decide` records a hash of what the person actually approved (the draft as shown, or the
version they edited); and `authorize` lets an execution step run only on that approved content.
A changed letter needs a new approval. Every decision, including a refused one, is written to the
audit log by the queue itself, so no caller can forget to log it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .policy import PolicyViolation, agent_policy, gates as gate_defs, standing_approvals
from .skills.pii_redact import TOKEN_RE


class ApprovalStateError(ValueError):
    """Raised when a decision is attempted on an approval that is no longer pending."""


class ApprovalMismatch(PermissionError):
    """Raised when an execution step tries to run content that was not approved."""


def content_sha(text: str) -> str:
    # 24 hex characters: long enough to be unique here, and never mistaken for a card number.
    return hashlib.sha256(text.encode()).hexdigest()[:24]


@dataclass
class Approval:
    gate: str
    approver: str
    action: str
    summary: str               # redacted text only
    payload: dict = field(default_factory=dict)
    agent: str | None = None   # which agent asked, for telemetry
    status: str = "pending"    # pending | approved | rejected | auto_standing
    standing_approval: str | None = None
    content_sha: str = ""      # hash of the draft as shown to the approver
    approved_sha: str | None = None   # hash of what the approver actually approved
    edited: bool = False       # approved a different version than the draft
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    id: str = field(default_factory=lambda: "A-" + uuid.uuid4().hex[:6])


def _standing_eligible(agent: str | None, action: str) -> bool:
    """A standing approval applies only if the agent's own policy marks the action eligible.
    Unknown agents and undefined actions fail closed."""
    if not agent:
        return False
    try:
        return bool(agent_policy(agent).action(action).get("standing_approval_eligible", False))
    except (PolicyViolation, FileNotFoundError):
        return False


class ApprovalQueue:
    def __init__(self, audit=None, backend: str | None = None):
        self.items: list[Approval] = []
        self._audit = audit          # an AuditLog; decisions are logged when it is set
        self._backend = backend

    def request(self, gate: str, action: str, summary: str, payload: dict | None = None,
                amount_usd: float | None = None, scope_hint: str = "", *,
                content: str | None = None, agent: str | None = None) -> Approval:
        defs = gate_defs()
        if gate not in defs:
            raise KeyError(f"unknown gate '{gate}'")
        payload = payload or {}
        shown = content if content is not None else summary + ("\n" + json.dumps(payload, sort_keys=True) if payload else "")
        item = Approval(gate=gate, approver=defs[gate]["approver"], action=action, summary=summary,
                        payload=payload, agent=agent, content_sha=content_sha(shown))
        sa = self._standing(agent, action, amount_usd, scope_hint)
        if sa:
            item.status = "auto_standing"
            item.standing_approval = sa["id"]
            item.approved_sha = item.content_sha
        self.items.append(item)
        return item

    @staticmethod
    def _standing(agent: str | None, action: str, amount_usd: float | None, scope_hint: str) -> dict | None:
        if not _standing_eligible(agent, action):
            return None
        for sa in standing_approvals():
            if sa["action"] != action:
                continue
            if "max_amount_usd" in sa and (amount_usd is None or amount_usd > sa["max_amount_usd"]):
                continue
            # the scope must name the same role token(s), e.g. [PARENT_1]
            tokens = TOKEN_RE.findall(sa["scope"])
            if tokens and not any(t in scope_hint for t in tokens):
                continue
            return sa
        return None

    def get(self, approval_id: str) -> Approval:
        item = next((i for i in self.items if i.id == approval_id), None)
        if item is None:
            raise KeyError(f"no approval '{approval_id}'")
        return item

    def decide(self, approval_id: str, approver: str, approve: bool, content: str | None = None) -> Approval:
        """Record a person's decision. `content` is the final version the person approved, if they
        changed the draft; without it, the draft exactly as shown is what gets approved."""
        item = self.get(approval_id)
        if item.status != "pending":
            raise ApprovalStateError(f"approval {item.id} is already {item.status}")
        if approver != item.approver:
            self._log(item, approver, "blocked", "wrong approver")
            raise PermissionError(f"{approver} cannot approve gate '{item.gate}' (needs {item.approver})")
        if approve:
            item.approved_sha = content_sha(content) if content is not None else item.content_sha
            item.edited = item.approved_sha != item.content_sha
            item.status = "approved"
        else:
            item.status = "rejected"
        self._log(item, approver, item.status, "approved an edited version" if item.edited else "")
        return item

    def authorize(self, approval_id: str, content: str) -> Approval:
        """Allow an execution step only for approved content, byte for byte."""
        item = self.get(approval_id)
        if item.status not in ("approved", "auto_standing"):
            raise ApprovalMismatch(f"approval {item.id} is {item.status}, not approved")
        if content_sha(content) != item.approved_sha:
            raise ApprovalMismatch(f"content differs from what the {item.approver} approved in {item.id}")
        return item

    def pending(self) -> list[Approval]:
        return [i for i in self.items if i.status == "pending"]

    def _log(self, item: Approval, approver: str, decision: str, notes: str) -> None:
        if self._audit is None:
            return
        from .audit import AuditRecord   # local import: audit does not depend on the queue
        rec = AuditRecord(agent="human", action="approval.decide", gate=item.gate, approver=approver,
                          decision=decision, backend=self._backend, approval_id=item.id,
                          for_agent=item.agent or "", for_action=item.action,
                          content_sha=item.approved_sha or item.content_sha, edited=item.edited,
                          notes=f"{item.action} ({item.id})" + (f"; {notes}" if notes else ""))
        self._audit.append(rec)
