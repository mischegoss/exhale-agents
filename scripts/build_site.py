#!/usr/bin/env python3
"""Build the GitHub Pages site into site/:

  index.html          the demo: four workflows, filled in from a run of the real code
                      (site_src/demo.html, src/exhale/showcase.py)
  audit.html          audit log viewer (scripts/build_audit_viewer.py)
  playground.html     sandbox: caregiver app, engineer view, red team (site_src/playground.html)
  playground-worker.js  runs Pyodide off the main thread (site_src/playground_worker.js)
  scorecard.html      eval scorecard (scripts/build_scorecard.py; needs reports/eval-report.json)
  exhale-bundle.zip   the Python package, policies, prompts and synthetic data the
                      playground loads into Pyodide in the visitor's browser

    python scripts/build_site.py
    python scripts/build_site.py --pyodide-url /pyodide/    # self-hosted Pyodide (for offline testing)
"""

import argparse
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from exhale import showcase  # noqa: E402

PYODIDE_VERSION = "0.29.5"
DEFAULT_PYODIDE_URL = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE_VERSION}/full/"

# Only what the playground needs. No tests, no reports, no scripts.
BUNDLE = [("src/exhale", "**/*.py"), ("policies", "**/*.yaml"), ("prompts", "*.md"),
          ("data/synthetic", "*"), ("data/recorded", "*"), ("evals/datasets", "redteam.jsonl")]


def build_bundle(out: Path) -> int:
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for base, pattern in BUNDLE:
            for f in sorted((ROOT / base).glob(pattern)):
                if f.is_file() and "__pycache__" not in f.parts:
                    z.write(f, f.relative_to(ROOT).as_posix())
                    n += 1
    return n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "site")
    ap.add_argument("--pyodide-url", default=DEFAULT_PYODIDE_URL)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([sys.executable, str(ROOT / "scripts/build_audit_viewer.py"), "--out", str(args.out / "audit.html")])
    if r.returncode:
        return r.returncode
    (args.out / "index.html").write_text(showcase.page())
    page = (ROOT / "site_src/playground.html").read_text().replace("__PYODIDE_URL__", args.pyodide_url)
    (args.out / "playground.html").write_text(page)
    worker = (ROOT / "site_src/playground_worker.js").read_text().replace("__PYODIDE_URL__", args.pyodide_url)
    (args.out / "playground-worker.js").write_text(worker)
    n = build_bundle(args.out / "exhale-bundle.zip")
    if (ROOT / "reports/eval-report.json").exists():
        r = subprocess.run([sys.executable, str(ROOT / "scripts/build_scorecard.py"), "--out", str(args.out / "scorecard.html")])
        if r.returncode:
            return r.returncode
    print(f"index.html (demo) + playground.html + exhale-bundle.zip ({n} files), Pyodide from {args.pyodide_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
