"""Skill eval: golden brain dumps with expected items. Reports task recall."""

import tempfile
from pathlib import Path

from common import ROOT, fresh_runtime, load_jsonl


def run(backend=None) -> dict:
    from exhale.agents import offload
    rows = load_jsonl(ROOT / "evals/datasets/offload_golden.jsonl")
    hit = total = 0
    misses = []
    with tempfile.TemporaryDirectory() as tmp:
        rt = fresh_runtime(Path(tmp), backend)
        for r in rows:
            res = offload.run(r["transcript"], rt)
            items = res.plan.items if res.plan else []
            for exp in r["expected"]:
                total += 1
                if any(i.kind == exp["kind"] and exp["contains"].lower() in (i.text + " " + (i.when or "")).lower() for i in items):
                    hit += 1
                else:
                    misses.append(f"{r['id']}: missing {exp['kind']} '{exp['contains']}'")
    return {"name": "Offload golden set", "cases": len(rows), "expected_items": total, "found": hit,
            "recall": round(hit / total, 3), "misses": misses,
            "pass": True, "bar": "Recall reported (no hard bar yet)"}


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=2))
