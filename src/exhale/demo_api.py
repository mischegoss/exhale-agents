"""The Monday demo's JSON API. One entry point for the page, in the browser (Pyodide) or locally.

    monday   run Monday at Exhale on the demo backend (a recorded Claude run if there is one)
    decide   approve or reject a waiting item, as a named person; refused for anyone else
    info     which backend is answering, and how much of the run was recorded

A decision on an item from the caregiver app, and anything else, is passed to the sandbox playground's API.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import asdict
from pathlib import Path

from . import playground
from .monday import run_monday
from .replay import demo_backend
from .runtime import Runtime


class MondaySession:
    def __init__(self, backend=None):
        self.backend = backend or demo_backend()
        self.rt = Runtime(backend=self.backend, audit_path=Path(tempfile.mkdtemp(prefix="exhale-monday-")) / "audit.jsonl")
        self.result: dict | None = None

    def info(self) -> dict:
        b = self.backend
        meta = getattr(b, "meta", {})
        return {"backend": b.name, "recorded": meta.get("recorded"), "model": meta.get("model"),
                "hits": getattr(b, "hits", None), "misses": getattr(b, "misses", None)}

    def queue(self) -> list[dict]:
        return [{"id": a.id, "gate": a.gate, "approver": a.approver, "action": a.action, "summary": a.summary,
                 "status": a.status} for a in self.rt.queue.items]

    def audit(self) -> dict:
        ok, why = self.rt.audit.verify()
        return {"records": len(self.rt.audit.records()), "chain_ok": ok, "detail": why}

    def monday(self) -> dict:
        if self.result is None:
            self.result = run_monday(self.rt)
        return {**self.result, "queue": self.queue(), "audit": self.audit(), "info": self.info()}

    def decide(self, approval_id: str, approver: str, approve: bool) -> dict:
        item = next((a for a in self.rt.queue.items if a.id == approval_id), None)
        if item is None:
            return {"error": "No such item."}
        try:
            self.rt.queue.decide(approval_id, approver, approve)   # the queue writes the audit record
            err = None
        except (PermissionError, ValueError) as e:
            err = str(e)
        return {"error": err, "queue": self.queue(), "audit": self.audit()}


_SESSION: MondaySession | None = None


def handle(request_json: str) -> str:
    global _SESSION
    req = json.loads(request_json)
    op = req.get("op")
    if op not in ("monday", "decide", "info", "monday_reset"):
        return playground.handle(request_json)
    if _SESSION is None or op == "monday_reset":
        _SESSION = MondaySession()
    s = _SESSION
    if op == "decide" and not any(a.id == req["id"] for a in s.rt.queue.items):
        return playground.handle(request_json)   # the item belongs to the caregiver app, not to Monday
    if op in ("monday", "monday_reset"):
        out = s.monday()
    elif op == "decide":
        out = s.decide(req["id"], req["approver"], bool(req["approve"]))
    else:
        out = s.info()
    return json.dumps(out, default=lambda o: asdict(o) if hasattr(o, "__dataclass_fields__") else str(o))
