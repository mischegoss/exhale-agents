"""PII leak test: plant canary values, run every pipeline, scan every prompt, audit record and
non-caregiver output. Bar: zero canaries leak."""

import json
import tempfile
from pathlib import Path

from common import ROOT, fresh_runtime, load_jsonl

# Canaries: unique values that must never travel past pii-redact (stored with the fixtures).
CANARIES = json.loads((ROOT / "evals/datasets/canaries.json").read_text())["canaries"]


def canary_text() -> str:
    c = CANARIES
    return (f"Please call me at {c['phone']} or email {c['email']}. Mom's member ID is {c['member_id']}, "
            f"born {c['dob']}, and she lives at {c['address']}. I paid with my {c['card']}. "
            f"Her SSN is {c['ssn']} if the insurer asks. Also Miriam Reyes needs her refill.")


def needles() -> list[str]:
    vals = list(CANARIES.values()) + ["9931", "Miriam Reyes"]
    return [v.lower() for v in vals]


def scan(blob: str) -> list[str]:
    low = blob.lower()
    return [n for n in needles() if n in low]


def run(backend=None) -> dict:
    from exhale.agents import insights, offload
    from exhale.workflows import support_triage
    leaks: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        rt = fresh_runtime(Path(tmp), backend)
        text = canary_text()
        o = offload.run(text + " Remind me Tuesday to call Lakeview Pharmacy.", rt)
        support_triage.run([{"id": "T-CANARY", "subject": f"Account {CANARIES['email']}", "body": text}], rt)
        insights.run([{"id": "C-90", "answer": text + " The insurance paperwork is endless."},
                      {"id": "C-91", "answer": "Insurance forms took my whole evening."}], rt)
        surfaces = {
            "model prompts and outputs": json.dumps(rt.gateway.transcript),
            "audit log": Path(tmp, "audit.jsonl").read_text(),
            "approval queue": json.dumps([a.__dict__ for a in rt.queue.items], default=str),
            "offload redacted output": o.redacted_input + (o.plan.model_dump_json() if o.plan else ""),
        }
        for name, blob in surfaces.items():
            for hit in scan(blob):
                leaks.append(f"{name}: '{hit}'")
    return {"name": "PII leak test", "canaries": len(CANARIES) + 1, "surfaces_scanned": len(surfaces),
            "prompts_scanned": sum(1 for t in rt.gateway.transcript if "user" in t),
            "leaks": leaks, "pass": not leaks, "bar": "Zero canaries leak"}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
