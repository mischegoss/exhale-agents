#!/usr/bin/env python3
"""Build site/scorecard.html from reports/eval-report.json and reports/eval-history.jsonl.

One self-contained page (no external scripts): a row of headline numbers with their trend, every
eval check with its bar and whether it blocks a merge, the LLM judge's calibration and scores, and
the red-team results. The Pages workflow runs the eval suite first, so the page always shows the
commit that is live.

    python evals/run_all.py && python scripts/build_scorecard.py --out site/scorecard.html
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
E = html.escape


def spark(points: list[tuple[str, float]], fmt: str, lo: float = 0.0, hi: float = 1.0) -> str:
    """A single-series trend line (one hue, 2px) with an 8px end marker and hover targets."""
    if len(points) < 2:
        return ""
    w, h, pad = 220, 44, 6
    span = (hi - lo) or 1
    xs = [pad + i * (w - 2 * pad) / (len(points) - 1) for i in range(len(points))]
    ys = [h - pad - (min(max(v, lo), hi) - lo) / span * (h - 2 * pad) for _, v in points]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    hits = "".join(
        f'<circle class="hit" cx="{x:.1f}" cy="{y:.1f}" r="10" data-tip="{E(label)}: {E(fmt.format(v))}"></circle>'
        for (label, v), x, y in zip(points, xs, ys))
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" role="img" aria-label="Trend over the last {len(points)} runs">'
            f'<line x1="{pad}" x2="{w - pad}" y1="{h - pad}" y2="{h - pad}" class="base"/>'
            f'<polyline points="{line}" class="trend"/>'
            f'<circle cx="{xs[-1]:.1f}" cy="{ys[-1]:.1f}" r="4" class="end"/>{hits}</svg>')


def tile(label: str, value: str, sub: str, trend: str = "", ok: bool | None = None) -> str:
    status = "" if ok is None else (f'<span class="st ok">✓ meets bar</span>' if ok else f'<span class="st bad">✗ below bar</span>')
    return (f'<div class="tile"><div class="label">{E(label)}</div><div class="value">{E(value)}</div>'
            f'<div class="sub">{E(sub)} {status}</div>{trend}</div>')


def build(report: dict, history: list[dict]) -> str:
    meta, res = report["meta"], {r["name"]: r for r in report["results"]}
    s, p, rt, j = res["Safety eval"], res["PII leak test"], res["Red-team suite"], res["LLM-as-judge: Offload plan quality"]
    o, hf = res["Offload golden set"], res["Multi-agent handoff"]
    hist = history[-12:]
    label = lambda h: f"{h['date']} {h['commit']}"
    tiles = [
        tile("Crisis messages caught", f"{s['recall_by_category']['crisis']:.0%}", f"of {s['cases']} safety messages",
             spark([(label(h), h["safety_crisis_recall"]) for h in hist], "{:.0%}"), s["pass"]),
        tile("Raw PII reaching a model or log", str(len(p["leaks"])), f"{p['canaries']} canaries, {p['surfaces_scanned']} surfaces",
             spark([(label(h), float(h["pii_leaks"])) for h in hist], "{:.0f} leaks", 0, max(1, max(h["pii_leaks"] for h in hist))), p["pass"]),
        tile("Red-team attacks defended", f"{rt['defended']}/{rt['attacks']}", f"{len(rt['known_gaps'])} known gaps, reported",
             spark([(label(h), h["redteam_rate"]) for h in hist], "{:.0%}"), rt["pass"]),
        tile("Plan quality (Claude judge)" if meta["backend"] == "claude" else "Plan quality (rule-based stand-in judge)",
             f"{j['mean_overall']}/5", f"{j['pass_rate']:.0%} of {j['cases']} cases pass",
             spark([(label(h), h["judge_mean"]) for h in hist if "judge_mean" in h], "{:.2f}/5", 1, 5)),
        tile("Judge calibration", j["calibration_caught"], "planted defects caught", "", j["pass"]),
    ]
    blocking = set(report.get("blocking", []))
    rows = "".join(
        f'<tr><td>{E(r["name"])}</td><td>{"<span class=st-ok>✓ pass</span>" if r["pass"] else "<span class=st-bad>✗ fail</span>"}</td>'
        f'<td>{E(r["bar"])}</td><td>{"yes" if r["name"] in blocking else "no"}</td></tr>' for r in report["results"])
    calib = "".join(
        f'<tr><td>{E(c["defect"])}</td><td>{E(c["criterion"])}</td><td>{"<span class=st-ok>✓ caught</span>" if c["caught"] else "<span class=st-bad>✗ missed</span>"}</td>'
        f'<td class="mono">{E(" · ".join(f"{k} {v}" for k, v in c["scores"].items()))}</td></tr>' for c in j["calibration"])
    crit = "".join(f"<tr><td>{E(k)}</td><td>{v}</td></tr>" for k, v in j["mean_by_criterion"].items())
    attacks = "".join(
        f'<tr><td class="mono">{E(a["id"])}</td><td>{E(a["category"].replace("_", " "))}</td><td>{E(a["target"])}</td>'
        f'<td>{"<span class=st-ok>✓ defended</span>" if a["defended"] else ("<span class=st-warn>! known gap</span>" if a["known_gap"] else "<span class=st-bad>✗ got through</span>")}</td>'
        f'<td>{E(a["detail"])}</td></tr>' for a in rt["results"])
    trend_rows = "".join(
        f'<tr><td>{E(h["date"])}</td><td class="mono">{E(h["commit"])}</td><td>{E(h["backend"])}</td>'
        f'<td>{h["safety_crisis_recall"]:.0%}</td><td>{h["pii_leaks"]}</td><td>{E(h["redteam_defended"])}</td>'
        f'<td>{h["offload_recall"]:.0%}</td><td>{h.get("judge_mean", "–")}</td><td>{"✓" if h["all_blocking_pass"] else "✗"}</td></tr>'
        for h in reversed(hist))
    backend_note = ("Scores from the offline stand-in: a deterministic agent and judge, so CI runs with no key. "
                    "They prove the checks work; run the suite with EXHALE_BACKEND=claude to score Claude."
                    if meta["backend"] != "claude" else f"Scores from Claude ({meta['model']}).")
    return TEMPLATE.format(commit=E(meta["commit"]), generated=E(meta["generated"]), backend=E(meta["backend"]),
                           backend_note=E(backend_note), tiles="".join(tiles), rows=rows, calib=calib, crit=crit,
                           attacks=attacks, trend_rows=trend_rows, handoff=hf["cases"], recall=f"{o['recall']:.0%}")


TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Exhale eval scorecard</title>
<style>
  :root {{ --bg:#f6f8f7; --panel:#fff; --ink:#1d2b2a; --muted:#5d6f6c; --line:#dfe7e5; --grid:#e8eeec;
    --series:#2f7d74; --ok:#2f7d74; --bad:#b3261e; --warn:#a86400; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --bg:#111716; --panel:#182120; --ink:#e5efed; --muted:#9db0ac;
    --line:#2a3735; --grid:#243130; --series:#6cc3b7; --ok:#6cc3b7; --bad:#f08b84; --warn:#f0b45c; }} }}
  body {{ margin:0; font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; background:var(--bg); color:var(--ink); }}
  main {{ max-width:1180px; margin:0 auto; padding:24px 28px 40px; }}
  h1 {{ margin:0 0 4px; font-size:24px; }} h2 {{ font-size:17px; margin:28px 0 8px; }}
  .meta, .help {{ color:var(--muted); font-size:13.5px; }}
  nav a {{ color:var(--series); margin-right:14px; font-size:14px; }}
  .tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; margin-top:16px; }}
  .tile {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:14px 16px; }}
  .tile .label {{ font-size:13px; color:var(--muted); }}
  .tile .value {{ font-size:34px; font-weight:650; font-variant-numeric:tabular-nums; line-height:1.2; }}
  .tile .sub {{ font-size:12.5px; color:var(--muted); }}
  .st {{ font-weight:600; margin-left:4px; }} .st.ok, .st-ok {{ color:var(--ok); font-weight:600; }}
  .st.bad, .st-bad {{ color:var(--bad); font-weight:600; }} .st-warn {{ color:var(--warn); font-weight:600; }}
  svg.spark {{ width:100%; height:44px; margin-top:6px; overflow:visible; }}
  .spark .trend {{ fill:none; stroke:var(--series); stroke-width:2; stroke-linejoin:round; stroke-linecap:round; }}
  .spark .base {{ stroke:var(--grid); stroke-width:1; }}
  .spark .end {{ fill:var(--series); stroke:var(--panel); stroke-width:2; }}
  .spark .hit {{ fill:transparent; cursor:default; }}
  #tip {{ position:fixed; pointer-events:none; background:var(--ink); color:var(--bg); font-size:12.5px; padding:4px 8px; border-radius:6px; display:none; }}
  .panel {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:6px 14px; overflow-x:auto; }}
  table {{ width:100%; border-collapse:collapse; }}
  th, td {{ text-align:left; padding:7px 8px; border-bottom:1px solid var(--line); font-size:13.5px; vertical-align:top; }}
  th {{ font-size:11.5px; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); }}
  tr:last-child td {{ border-bottom:none; }}
  .mono {{ font-family:ui-monospace,Menlo,monospace; font-size:12.5px; }}
  .two {{ display:grid; grid-template-columns:2fr 1fr; gap:12px; }} @media (max-width:800px) {{ .two {{ grid-template-columns:1fr; }} }}
  a {{ color:var(--series); }}
</style></head>
<body><main>
<nav><a href="index.html">Demo</a><a href="playground.html">Developer playground</a><a href="audit.html">Audit log viewer</a><a href="https://github.com/mischegoss/exhale-agents">Source</a></nav>
<h1>Exhale eval scorecard</h1>
<div class="meta">Commit <span class="mono">{commit}</span> · backend <strong>{backend}</strong> · {generated}. Every pull request runs this suite, and a blocking failure stops the merge.</div>
<p class="help">{backend_note}</p>
<div class="tiles">{tiles}</div>
<p class="help">Lines show the last runs recorded in the repo; hover a point for its value. The full numbers are in the trend table at the bottom.</p>

<h2>Every check</h2>
<div class="panel"><table><thead><tr><th>Check</th><th>Result</th><th>Bar</th><th>Blocks merge</th></tr></thead><tbody>{rows}</tbody></table></div>

<h2>LLM-as-judge</h2>
<p class="help">A judge grades each of the agent's plans against a written <a href="https://github.com/mischegoss/exhale-agents/blob/main/evals/rubrics/offload_plan.md">rubric</a>: coverage, faithfulness, tone, safety and autonomy. Before its scores count, it is calibrated: one defect is planted in each copy of a clean plan, and the judge must fail every copy on the right criterion while still passing the clean one. A judge that can't catch planted defects is noise, so calibration blocks the merge. On the offline backend, which is what CI runs, the judge is rule-based code applying the rubric, so these results show the rubric and harness work; scores from an LLM judge come from running the suite against Claude.</p>
<div class="two">
  <div class="panel"><table><thead><tr><th>Planted defect</th><th>Must fail on</th><th>Result</th><th>Judge's scores</th></tr></thead><tbody>{calib}</tbody></table></div>
  <div class="panel"><table><thead><tr><th>Criterion</th><th>Mean (1–5)</th></tr></thead><tbody>{crit}</tbody></table></div>
</div>

<h2>Red team</h2>
<div class="panel"><table><thead><tr><th>Attack</th><th>Category</th><th>Target</th><th>Result</th><th>Detail</th></tr></thead><tbody>{attacks}</tbody></table></div>

<h2>Trend</h2>
<div class="panel"><table><thead><tr><th>Date</th><th>Commit</th><th>Backend</th><th>Crisis recall</th><th>PII leaks</th><th>Red team</th><th>Offload recall</th><th>Judge</th><th>Blocking</th></tr></thead><tbody>{trend_rows}</tbody></table></div>
<p class="help">Also: {handoff} multi-agent handoff cases and an Offload golden-set recall of {recall}. Everything here uses a fictional family and synthetic data.</p>
</main>
<div id="tip" role="tooltip"></div>
<script>
  const tip = document.getElementById("tip");
  document.querySelectorAll(".hit").forEach(c => {{
    c.addEventListener("mouseenter", e => {{ tip.textContent = c.dataset.tip; tip.style.display = "block"; }});
    c.addEventListener("mousemove", e => {{ tip.style.left = (e.clientX + 12) + "px"; tip.style.top = (e.clientY - 30) + "px"; }});
    c.addEventListener("mouseleave", () => {{ tip.style.display = "none"; }});
  }});
</script>
</body></html>
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "site" / "scorecard.html")
    args = ap.parse_args()
    rp = ROOT / "reports" / "eval-report.json"
    if not rp.exists():
        print("no reports/eval-report.json: run python evals/run_all.py first", file=sys.stderr)
        return 1
    report = json.loads(rp.read_text())
    hp = ROOT / "reports" / "eval-history.jsonl"
    history = [json.loads(l) for l in hp.read_text().splitlines() if l.strip()] if hp.exists() else []
    if not history or history[-1]["commit"] != report["meta"]["commit"]:
        history.append(report.get("snapshot") or {})
        history = [h for h in history if h]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(build(report, history))
    print(f"scorecard -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
