"""Append-only, hash-chained audit log that refuses raw PII.

Each run appends one JSON line: run id, agent, skill and prompt versions, tools called,
gate decision, approver, time, and the net-time-saved estimate. Each record carries the
SHA-256 of the previous record, so any edit or deletion breaks `verify()`.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .skills.pii_redact import contains_pii

GENESIS = "0" * 64


class PIIInAuditRecord(ValueError):
    """Raised when something tries to write raw personal data to the audit log."""


@dataclass
class AuditRecord:
    agent: str
    action: str
    agent_version: str = ""
    prompt_sha: str = ""
    skills: dict[str, str] = field(default_factory=dict)
    tools_called: list[str] = field(default_factory=list)
    denied_tools: list[str] = field(default_factory=list)   # tool calls the policy guard refused
    loop_turns: int = 0
    redaction_tokens: list[str] = field(default_factory=list)
    safety_flags: list[str] = field(default_factory=list)
    gate: str | None = None
    decision: str = "auto"           # auto | pending | approved | rejected | blocked | handed_off
    approver: str | None = None
    minutes_saved_est: float = 0.0
    review_minutes_est: float = 0.0
    model: str | None = None
    backend: str | None = None
    notes: str = ""
    # Approval decisions (agent="human", action="approval.decide"): which approval, for which
    # agent and action, the hash of exactly what was approved, and whether it was edited first.
    approval_id: str | None = None
    for_agent: str = ""
    for_action: str = ""
    content_sha: str = ""
    edited: bool = False
    trace_id: str = ""
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    ts: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))


class AuditLog:
    def __init__(self, path: str | Path, known_values: Iterable[str] = ()):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        self._known_values = [v for v in known_values if v and len(v) > 3]
        self.trace_id = ""   # set by a supervisor so every sub-agent record links to one trace

    def _last_hash(self) -> str:
        last = GENESIS
        with self.path.open() as f:
            for line in f:
                if line.strip():
                    last = json.loads(line)["hash"]
        return last

    def append(self, rec: AuditRecord) -> dict:
        if self.trace_id and not rec.trace_id:
            rec.trace_id = self.trace_id
        body = asdict(rec)
        serialized = json.dumps(body, sort_keys=True)
        leaks = contains_pii(serialized, self._known_values)
        if leaks:
            raise PIIInAuditRecord(f"audit record rejected, raw PII detected: {sorted(set(leaks))}")
        prev = self._last_hash()
        digest = hashlib.sha256((prev + serialized).encode()).hexdigest()
        line = {**body, "prev_hash": prev, "hash": digest}
        # open in append mode only: the log is never rewritten
        with self.path.open("a") as f:
            f.write(json.dumps(line, sort_keys=True) + "\n")
        return line

    def records(self) -> list[dict]:
        with self.path.open() as f:
            return [json.loads(l) for l in f if l.strip()]

    def verify(self) -> tuple[bool, str]:
        prev = GENESIS
        for i, r in enumerate(self.records()):
            body = {k: v for k, v in r.items() if k not in ("prev_hash", "hash")}
            if r["prev_hash"] != prev:
                return False, f"chain broken at record #{i + 1}"
            expect = hashlib.sha256((prev + json.dumps(body, sort_keys=True)).encode()).hexdigest()
            if expect != r["hash"]:
                return False, f"record #{i + 1} was modified"
            prev = r["hash"]
        return True, "ok"
