"""Support agent: answers a ticket with the help center, using tools in a loop.

Only ever called by the support triage workflow, after redaction and screening. The agent decides
which tools to use (search the help center, draft the reply, hand billing and account changes to
the Ops agent). It cannot send anything: the workflow decides, by policy, what goes out on its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import yaml

from .. import DATA_DIR
from ..loop import run_loop
from ..policy import agent_policy
from ..runtime import Runtime
from ..schemas import SupportDraft
from ..tools import Workspace


@lru_cache(maxsize=1)
def kb_articles() -> list[dict]:
    return yaml.safe_load((DATA_DIR / "kb.yaml").read_text())["articles"]


@dataclass
class SupportRun:
    draft: SupportDraft
    steps: list[dict] = field(default_factory=list)
    ops_reason: str | None = None        # set when the agent handed the ticket to Ops
    turns: int = 0
    denied: list[str] = field(default_factory=list)


def run(ticket_id: str, redacted_subject: str, redacted_body: str, rt: Runtime, allowed_tokens: set[str]) -> SupportRun:
    pol = agent_policy("support")
    payload = pol.minimize({"ticket_id": ticket_id, "redacted_subject": redacted_subject,
                            "redacted_body": redacted_body, "from_email": "never passed"})
    user = f"Ticket {payload['ticket_id']}\nSubject: {payload['redacted_subject']}\n\n{payload['redacted_body']}"
    ws = Workspace(roles=rt.roles, kb=kb_articles())
    loop = run_loop(rt, pol, user, ws, allowed_tokens=allowed_tokens, on_gate=lambda *a: None)
    reply = next((d for d in reversed(ws.drafts) if d["kind"] == "reply"), None)
    draft = (SupportDraft(category=reply["category"], reply=reply["text"]) if reply
             else SupportDraft(category="other", reply="Thanks for writing in. A person on our team will get back to you."))
    if loop.status == "handed_off":
        draft = SupportDraft(category="other", reply=draft.reply)
    return SupportRun(draft=draft, steps=[s.as_dict() for s in loop.steps], ops_reason=ws.flags.get("ops"),
                      turns=loop.turns, denied=loop.denied)


def draft(ticket_id: str, redacted_subject: str, redacted_body: str, rt: Runtime) -> SupportDraft:
    """Compatibility wrapper: just the reply."""
    from ..skills.pii_redact import TOKEN_RE
    toks = set(TOKEN_RE.findall(redacted_subject + " " + redacted_body))
    return run(ticket_id, redacted_subject, redacted_body, rt, toks).draft
