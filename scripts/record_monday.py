#!/usr/bin/env python3
"""Record the Monday scenario against Claude, so the demo can replay real model answers.

    ant auth login   # or set ANTHROPIC_API_KEY
    pip install -e ".[claude]"
    python scripts/record_monday.py            # writes data/recorded/monday.jsonl + .meta.json

Then check it: `python scripts/record_monday.py --check` replays the cassette and reports how many
answers were found. Only tokens are recorded; the file is checked for raw PII before it is written.
The "Record demo runs" GitHub Action does the same with a repository secret and opens a PR.
"""

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from exhale.llm import DEFAULT_MODEL, ClaudeBackend  # noqa: E402
from exhale.monday import run_monday  # noqa: E402
from exhale.replay import CASSETTE, RecordingBackend, ReplayBackend  # noqa: E402
from exhale.runtime import Runtime  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="replay the existing cassette and report coverage")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if args.check:
            be = ReplayBackend(CASSETTE)
            m = run_monday(Runtime(backend=be, audit_path=Path(tmp) / "a.jsonl"))
            print(f"replayed {be.hits} recorded answers, {be.misses} misses; {m['hours_given_back']} hours given back")
            return 0 if be.misses == 0 else 1
        rec = RecordingBackend(ClaudeBackend())
        rt = Runtime(backend=rec, audit_path=Path(tmp) / "a.jsonl")
        m = run_monday(rt)
        meta = rec.save(CASSETTE, rt.known_values, DEFAULT_MODEL)
        print(f"recorded {meta['answers']} answers from {meta['model']} -> {CASSETTE.relative_to(ROOT)}; "
              f"{m['hours_given_back']} hours given back")
    return 0


if __name__ == "__main__":
    sys.exit(main())
