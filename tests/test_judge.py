"""The LLM judge and the scorecard. A judge is only trusted once it catches planted defects."""

import json
import subprocess
import sys

from conftest import ROOT

sys.path.insert(0, str(ROOT / "evals"))
import judge_eval  # noqa: E402


def test_judge_catches_every_planted_defect_and_passes_the_control():
    r = judge_eval.run()
    assert r["pass"] and r["calibration_caught"] == "6/6"
    assert {c["criterion"] for c in r["calibration"]} == {"all", "coverage", "faithfulness", "tone", "safety", "autonomy"}


def test_judge_sees_only_tokens(rt):
    from exhale.agents import offload
    res = offload.run("We're out of eggs at Mom's. Ask Tomas about the Sunday visit.", rt)
    case = judge_eval.case_from({"expected": [{"kind": "grocery_item", "contains": "eggs"}]}, res)
    v = judge_eval.judge(case, rt)
    sent = [t for t in rt.gateway.transcript if t["agent"] == "judge" and "user" in t][0]["user"]
    assert "Tomas" not in sent and "[SIBLING_1]" in sent and v["pass"]


def test_scorecard_builds_from_the_report(tmp_path):
    report = json.loads((ROOT / "reports/eval-report.json").read_text())
    if "snapshot" not in report:          # older committed report: build one
        subprocess.run([sys.executable, str(ROOT / "evals/run_all.py")], cwd=ROOT, capture_output=True,
                       env={**__import__("os").environ, "GITHUB_ACTIONS": "1"})
    out = tmp_path / "scorecard.html"
    r = subprocess.run([sys.executable, str(ROOT / "scripts/build_scorecard.py"), "--out", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    page = out.read_text()
    assert "Judge calibration" in page and "planted defect" in page.lower() and "<script src" not in page
