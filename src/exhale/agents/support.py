"""Support agent: drafts replies. Only ever called by the support triage workflow, after redaction and screening."""

from __future__ import annotations

from ..policy import agent_policy
from ..runtime import Runtime
from ..schemas import SupportDraft


def draft(ticket_id: str, redacted_subject: str, redacted_body: str, rt: Runtime) -> SupportDraft:
    pol = agent_policy("support")
    pol.require_tool("kb.search")
    pol.require_tool("reply.draft")
    payload = pol.minimize({"ticket_id": ticket_id, "redacted_subject": redacted_subject,
                            "redacted_body": redacted_body, "from_email": "never passed"})
    user = f"Ticket {payload['ticket_id']}\nSubject: {payload['redacted_subject']}\n\n{payload['redacted_body']}"
    return rt.gateway.complete(pol.name, pol.prompt_text, user, SupportDraft, model=pol.model)
