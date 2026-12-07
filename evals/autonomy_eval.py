"""Autonomy by risk tier: every policy stays within its tier's ceiling, every approval decision is
logged with a hash of what was approved, and the readiness report is built from that evidence.

The readiness table comes from one simulated day (src/exhale/scenario.py). A day has a handful
of decisions, so most actions show how many more they need: that is the honest state, not a
failure. Promotion is a recommendation for a person; nothing here changes a policy.
"""

import json
import tempfile
from pathlib import Path

from common import ROOT  # noqa: F401  (puts src/ on the path)


def run(backend=None) -> dict:
    from exhale.autonomy import readiness, validate
    from exhale.policy import PolicyViolation, all_agent_policies
    from exhale.scenario import run_day

    problems: list[str] = []
    try:
        pols = all_agent_policies()   # each one is validated against its tier as it loads
        for p in pols:
            validate(p.raw)
    except PolicyViolation as e:
        problems.append(str(e))

    with tempfile.TemporaryDirectory() as tmp:
        rt = run_day(Path(tmp) / "audit.jsonl", backend=backend)
        records = rt.audit.records()
    decisions = [r for r in records if r["action"] == "approval.decide"]
    for r in decisions:
        if not (r.get("for_action") and r.get("content_sha") and r.get("approval_id")):
            problems.append(f"decision without approval id, action or content hash: {r['run_id']}")
    sends = [r for r in records if r["action"] == "appeal.send" and r["decision"] == "approved"]
    for r in sends:
        match = [d for d in decisions if d.get("approval_id") == r.get("approval_id") and d["decision"] == "approved"]
        if not match or match[-1]["content_sha"] != r.get("content_sha"):
            problems.append("an appeal was sent without a matching approved hash")
    rows = readiness(records)
    return {"name": "Autonomy by risk tier", "pass": not problems, "problems": problems,
            "decisions_logged": len(decisions), "sends_checked": len(sends), "readiness": rows,
            "bar": "Every policy within its tier's ceiling; every decision logged with a hash of what was approved; "
                   "nothing sent that was not approved"}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
