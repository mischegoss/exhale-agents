#!/usr/bin/env python3
"""Record the demo against Claude, so the page can show real model answers.

    ant auth login   # or set ANTHROPIC_API_KEY
    pip install -e ".[claude]"
    python scripts/record_demo.py            # writes data/recorded/demo.jsonl + .meta.json

Then check it: `python scripts/record_demo.py --check` replays the recording and fails if an answer
is missing. It records only the demo's four examples, so it makes a small number of calls. Only
tokens are recorded; the file is checked for raw PII before it is written. The "Record demo runs"
GitHub Action does the same with a repository secret and opens a PR.
"""

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from exhale import showcase  # noqa: E402
from exhale.llm import DEFAULT_MODEL, ClaudeBackend  # noqa: E402
from exhale.replay import CASSETTE, RecordingBackend, ReplayBackend  # noqa: E402
from exhale.runtime import Runtime  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="replay the existing recording")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        audit = Path(tmp) / "a.jsonl"
        if args.check:
            be = ReplayBackend(CASSETTE)
            showcase.build(be, audit)   # raises if an answer is missing or the story changed
            print(f"replayed {be.hits} recorded answers")
            return 0
        rec = RecordingBackend(ClaudeBackend())
        showcase.build(rec, audit)
        meta = rec.save(CASSETTE, Runtime(backend=rec, audit_path=audit).known_values, DEFAULT_MODEL)
        print(f"recorded {meta['answers']} answers from {meta['model']} -> {CASSETTE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
