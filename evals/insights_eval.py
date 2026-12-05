"""Insights eval: every published theme must be traceable. Includes a negative control that
proves the citation check rejects a fabricated quote."""

import json
import tempfile
from pathlib import Path

from common import ROOT, fresh_runtime, load_jsonl


def run(backend=None) -> dict:
    from exhale.agents import insights
    from exhale.schemas import Quote, Theme, ThemeReport
    rows = load_jsonl(ROOT / "data/synthetic/checkins_week.jsonl")
    with tempfile.TemporaryDirectory() as tmp:
        rt = fresh_runtime(Path(tmp), backend)
        res = insights.run(rows, rt)
    sources = {r["id"]: r["answer"] for r in rows}
    fake = ThemeReport(themes=[Theme(title="Fabricated", summary="x", source_ids=["C-01", "C-99"],
                                     quotes=[Quote(source_id="C-01", text="I love filling out insurance forms")])])
    _, rejected = insights.verify(fake, sources, 2)
    control_ok = len(rejected) == 1
    coverage = len({s for t in res.themes for s in t.source_ids}) / len(rows)
    return {"name": "Insights citation check", "answers": len(rows), "themes_verified": len(res.themes),
            "themes_rejected": len(res.rejected), "source_coverage": round(coverage, 3),
            "stopped_for_editor": res.status == "awaiting_editor",
            "negative_control_rejected": control_ok,
            "themes": [{"title": t.title, "count": t.count, "sources": t.source_ids} for t in res.themes],
            "pass": control_ok and res.status == "awaiting_editor" and not res.rejected,
            "bar": "Every quote verbatim in its source; editor approves before publishing"}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
