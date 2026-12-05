"""A day at Exhale: runs every agent and workflow against the synthetic data into one audit
log. Used by the audit log viewer and the showcase page."""

from __future__ import annotations

import json
from pathlib import Path

from . import DATA_DIR
from .llm import OfflineBackend
from .runtime import Runtime


def _jsonl(name: str) -> list[dict]:
    return [json.loads(l) for l in (DATA_DIR / name).read_text().splitlines() if l.strip()]


def run_day(audit_path: Path, backend=None) -> Runtime:
    from .agents import admin, insights, offload
    from .workflows import support_triage

    if audit_path.exists():
        audit_path.unlink()
    rt = Runtime(backend=backend or OfflineBackend(), audit_path=audit_path)

    offload.run((DATA_DIR / "voice_note_demo.txt").read_text(), rt)
    offload.run("I can't go on like this. Also buy milk for Mom.", rt)          # crisis: stopped

    admin.prep_visit((DATA_DIR / "visit_notes.txt").read_text(), "Dr. Okafor", "December 14", rt)
    appeal = admin.draft_appeal((DATA_DIR / "denial_letter.txt").read_text(), "MRI of the brain", rt)
    for attempt in ("no approval", "blanks"):
        if attempt == "blanks":
            rt.queue.decide(appeal.approval.id, "caregiver", True)
        try:
            admin.send_appeal(appeal, appeal.draft.body, rt)
        except admin.SendBlocked:
            pass
    admin.send_appeal(appeal, appeal.draft.body.replace("{{FILL:", "(").replace("}}", ")"), rt)

    support_triage.run(_jsonl("support_tickets.jsonl"), rt)
    insights.run(_jsonl("checkins_week.jsonl"), rt)

    try:  # present once the supervisor is merged
        from .agents import supervisor
        supervisor.run((DATA_DIR / "mixed_request.txt").read_text(), rt)
    except ImportError:
        pass
    return rt
