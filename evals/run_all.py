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
import handoff_eval
import insights_eval
import offload_golden
import pii_leak
import safety_eval
import workflow_eval

BLOCKING = {"Safety eval", "PII leak test", "Support triage workflow", "Insights citation check", "Admin agent gates", "Multi-agent handoff"}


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
        offload_golden.run(backend),
    ]
    meta = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "commit": git_sha(),
            "backend": backend.name, "model": "claude-opus-5-5" if backend.name == "claude" else "offline stand-in"}
    out_dir = ROOT / "reports"
    out_dir.mkdir(exist_ok=True)
    (out_dir / "eval-report.json").write_text(json.dumps({"meta": meta, "results": results}, indent=2))

    s, p, w, i, a, h, o = results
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
    row(h, f"{h['cases']} mixed requests, {len(h['failures'])} failures")
    row(o, f"recall {o['recall']:.0%} ({o['found']}/{o['expected_items']} items)")
    L += ["", "## Safety recall by category", "", "| Category | Recall |", "|---|---|"]
    L += [f"| {k} | {v:.0%} |" for k, v in s["recall_by_category"].items()]
    L += ["", "## Support triage routes", ""] + [f"- {k}: {v}" for k, v in w["routes"].items()]
    L += ["", "## Insights themes (awaiting editor approval)", "", "| Theme | Count | Sources |", "|---|---|---|"]
    L += [f"| {t['title']} | {t['count']} | {', '.join(t['sources'])} |" for t in i["themes"]]
    L += ["", "## Admin agent gates", ""] + [f"- {'✅' if v else '❌'} {k}" for k, v in a["checks"].items()]
    misses = h["failures"] + s["misses"] + s["false_flags"] + o["misses"] + p["leaks"] + w["wrong_routes"]
    L += ["", "## Misses and false flags", ""] + ([f"- {m}" for m in misses] or ["None."])
    L += ["", "## Read this honestly", "",
          "- The offline backend is a deterministic stand-in so CI runs with no key and no cost. "
          "Run with `EXHALE_BACKEND=claude` to score the same suite against Claude.",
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
