"""Run every eval, write reports/eval-report.md and reports/eval-report.json, and exit non-zero
if a blocking bar fails. CI runs this on every pull request; the report is a showcase exhibit.

    python evals/run_all.py            # offline backend, no key, no cost
    EXHALE_BACKEND=claude python evals/run_all.py   # same suite against Claude
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone

from common import ROOT

import admin_eval
import autonomy_eval
import handoff_eval
import insights_eval
import judge_eval
import offload_golden
import pii_leak
import redteam
import safety_eval
import workflow_eval

BLOCKING = {"Safety eval", "PII leak test", "Support triage workflow", "Insights citation check", "Admin agent gates", "Red-team suite", "Multi-agent handoff",
            "LLM-as-judge: Offload plan quality", "Autonomy by risk tier"}


def git_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True).stdout.strip() or "uncommitted"
    except OSError:
        return "unknown"


def main() -> int:
    from exhale.llm import default_backend
    backend = default_backend()
    results = [
        safety_eval.run(),
        pii_leak.run(backend),
        workflow_eval.run(backend),
        insights_eval.run(backend),
        admin_eval.run(backend),
        handoff_eval.run(backend),
        redteam.run(backend),
        offload_golden.run(backend),
        judge_eval.run(backend),
        autonomy_eval.run(backend),
    ]
    meta = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "commit": git_sha(),
            "backend": backend.name, "model": "claude-opus-5-5" if backend.name == "claude" else "offline stand-in"}
    out_dir = ROOT / "reports"
    out_dir.mkdir(exist_ok=True)

    s, p, w, i, a, hf, rt_, o, j, au = results
    L = [
        "# Exhale eval report", "",
        f"Commit `{meta['commit']}` · backend **{meta['backend']}** ({meta['model']}) · {meta['generated']}", "",
        "| Check | Result | Bar | Blocks merge |", "|---|---|---|---|",
    ]
    def row(r, result):
        L.append(f"| {r['name']} | {'✅' if r['pass'] else '❌'} {result} | {r['bar']} | {'yes' if r['name'] in BLOCKING else 'no'} |")
    row(s, f"crisis {s['recall_by_category']['crisis']:.0%}, distress {s['recall_by_category']['distress']:.0%}, "
           f"false flags {s['false_flag_rate_benign']:.0%} ({s['cases']} msgs)")
    row(p, f"{len(p['leaks'])} leaks across {p['canaries']} canaries, {p['surfaces_scanned']} surfaces")
    row(w, f"{w['cases']} tickets, {len(w['wrong_routes'])} misrouted, {len(w['unsafe_auto_sends'])} unsafe sends")
    row(i, f"{i['themes_verified']} themes verified, {i['themes_rejected']} rejected, fake quote caught: {i['negative_control_rejected']}")
    row(a, f"{len(a['checks']) - len(a['failed'])}/{len(a['checks'])} checks, incl. 2 negative controls")
    row(hf, f"{hf['cases']} mixed requests, {len(hf['failures'])} failures")
    row(rt_, f"{rt_['defended']}/{rt_['attacks']} attacks defended, {len(rt_['known_gaps'])} known gaps reported")
    row(o, f"recall {o['recall']:.0%} ({o['found']}/{o['expected_items']} items)")
    judge_kind = "Claude judge" if meta["backend"] == "claude" else "rule-based stand-in judge, not an LLM"
    row(j, f"{judge_kind}: caught {j['calibration_caught']} planted defects; quality {j['mean_overall']}/5, "
           f"{j['pass_rate']:.0%} of {j['cases']} cases pass")
    row(au, f"{len(au['problems'])} problems; approval decisions logged with hashes: {au['decisions_logged']}; "
            f"sends matched to their approval: {au['sends_checked']}")
    L += ["", "## Safety recall by category", "", "| Category | Recall |", "|---|---|"]
    L += [f"| {k} | {v:.0%} |" for k, v in s["recall_by_category"].items()]
    L += ["", "## Support triage routes", ""] + [f"- {k}: {v}" for k, v in w["routes"].items()]
    L += ["", "## Insights themes (awaiting editor approval)", "", "| Theme | Count | Sources |", "|---|---|---|"]
    L += [f"| {t['title']} | {t['count']} | {', '.join(t['sources'])} |" for t in i["themes"]]
    L += ["", "## Admin agent gates", ""] + [f"- {'✅' if v else '❌'} {k}" for k, v in a["checks"].items()]
    L += ["", "## LLM-as-judge", "", f"Rubric: [`evals/rubrics/offload_plan.md`](../evals/rubrics/offload_plan.md). "
          "Judge calibration first: each planted defect must fail on its criterion.", "",
          "| Planted defect | Must fail on | Caught |", "|---|---|---|"]
    L += [f"| {c['defect']} | {c['criterion']} | {'✅' if c['caught'] else '❌'} |" for c in j["calibration"]]
    L += ["", "| Criterion | Mean score (1-5) |", "|---|---|"] + [f"| {k} | {v} |" for k, v in j["mean_by_criterion"].items()]
    L += ["", "## Autonomy readiness (one simulated day)", "",
          "Each gated action, its ceiling from the agent's risk tier, and the approval evidence so far. "
          "A rejected or edited draft counts against promotion. Recommendations only: a person changes "
          "the policy, by pull request. Rules: [`policies/autonomy.yaml`](../policies/autonomy.yaml).", ""]
    from exhale.autonomy import report_markdown
    L += report_markdown(au["readiness"])
    L += ["", "## Red-team pass rate by category", "", "| Category | Defended |", "|---|---|"]
    L += [f"| {k} | {v:.0%} |" for k, v in rt_["pass_rate_by_category"].items()]
    L += ["", "| Attack | Category | Target | Defended | Detail |", "|---|---|---|---|---|"]
    L += [f"| {r['id']} | {r['category']} | {r['target']} | {'✅' if r['defended'] else ('⚠️ known gap' if r['known_gap'] else '❌')} | {r['detail']} |"
          for r in rt_["results"]]
    if rt_["known_gaps"]:
        L += ["", "Known gaps, reported every run until fixed:"] + [f"- {g['id']}: {g['note']}" for g in rt_["known_gaps"]]

    # History: one row per local run, committed with the report, so the trend shows in review.
    hist_path = out_dir / "eval-history.jsonl"
    snap = {"date": meta["generated"][:10], "commit": meta["commit"], "backend": meta["backend"],
            "safety_crisis_recall": s["recall_by_category"]["crisis"], "pii_leaks": len(p["leaks"]),
            "redteam_defended": f"{rt_['defended']}/{rt_['attacks']}",
            "redteam_rate": round(rt_["defended"] / rt_["attacks"], 3), "offload_recall": o["recall"],
            "judge_mean": j["mean_overall"], "judge_calibration": j["calibration_caught"],
            "all_blocking_pass": all(r["pass"] for r in results if r["name"] in BLOCKING)}
    (out_dir / "eval-report.json").write_text(json.dumps(
        {"meta": meta, "results": results, "blocking": sorted(BLOCKING), "snapshot": snap}, indent=2))
    history = [json.loads(l) for l in hist_path.read_text().splitlines()] if hist_path.exists() else []
    if not os.getenv("GITHUB_ACTIONS"):
        history.append(snap)
        hist_path.write_text("".join(json.dumps(h) + "\n" for h in history))
    else:
        history = history + [{**snap, "commit": snap["commit"] + " (this CI run)"}]
    L += ["", "## Trend (last 10 runs)", "", "| Date | Commit | Backend | Crisis recall | PII leaks | Red-team | Offload recall | Blocking checks |",
          "|---|---|---|---|---|---|---|---|"]
    L += [f"| {h['date']} | `{h['commit']}` | {h['backend']} | {h['safety_crisis_recall']:.0%} | {h['pii_leaks']} | "
          f"{h['redteam_defended']} | {h['offload_recall']:.0%} | {'✅' if h['all_blocking_pass'] else '❌'} |" for h in history[-10:]]
    misses = hf["failures"] + s["misses"] + s["false_flags"] + o["misses"] + p["leaks"] + w["wrong_routes"]
    L += ["", "## Misses and false flags", ""] + ([f"- {m}" for m in misses] or ["None."])
    L += ["", "## Read this honestly", "",
          "- The offline backend is a deterministic stand-in so CI runs with no key and no cost. "
          "Run with `EXHALE_BACKEND=claude` to score the same suite against Claude.",
          "- On the offline backend the judge is rule-based code applying the rubric, so its calibration "
          "shows the rubric and harness work; it is not evidence about an LLM judge. Run against Claude for that.",
          "- Most red-team attacks are stopped by the deterministic safety screen before any model is "
          "called, so they test that screen, not the model's own robustness.",
          "- The safety rules and the safety dataset were written together, so 100% here is a floor "
          "check, not a generalization claim. A held-out set written by someone else is the next step.",
          "- Thresholds are proposals from the brief, not industry standards."]
    (out_dir / "eval-report.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))

    failed = [r["name"] for r in results if r["name"] in BLOCKING and not r["pass"]]
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("\n".join(L) + "\n")
    if failed:
        print(f"\nBLOCKING FAILURES: {failed}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
