#!/usr/bin/env python3
"""Build the audit log viewer: one self-contained HTML page (no external scripts, no network)
from a real audit log produced by running every agent on the synthetic data.

    python scripts/build_audit_viewer.py            # writes site/audit.html
    python scripts/build_audit_viewer.py --log runs/audit.jsonl

The page re-computes every SHA-256 in the browser, so a reader can check the hash chain
themselves, and has a "tamper" button that edits one record to show the chain breaking.
"""

import argparse
import html
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from exhale.audit import AuditLog  # noqa: E402
from exhale.runtime import known_values  # noqa: E402
from exhale.skills.pii_redact import contains_pii  # noqa: E402
from exhale import DATA_DIR  # noqa: E402


def build(log_path: Path, out: Path) -> dict:
    log = AuditLog(log_path)
    lines = [l for l in log_path.read_text().splitlines() if l.strip()]
    records = []
    for line in lines:
        r = json.loads(line)
        body = {k: v for k, v in r.items() if k not in ("prev_hash", "hash")}
        # the exact bytes that were hashed, so the browser can re-check them
        records.append({"canonical": json.dumps(body, sort_keys=True), "prev_hash": r["prev_hash"], "hash": r["hash"]})
    ok, why = log.verify()
    raw = log_path.read_text()
    leaks = contains_pii(raw, known_values(DATA_DIR / "family.yaml"))
    stats = {"records": len(records), "chain_ok": ok, "chain_detail": why, "pii_found": leaks,
             "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    template = (ROOT / "site_src" / "audit_viewer.html").read_text()
    page = (template.replace("/*__DATA__*/null", json.dumps(records))
                    .replace("/*__STATS__*/null", json.dumps(stats))
                    .replace("__GENERATED__", html.escape(stats["generated"])))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    return stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", type=Path, help="existing audit log; default runs a fresh demo day")
    ap.add_argument("--out", type=Path, default=ROOT / "site" / "audit.html")
    args = ap.parse_args()
    log = args.log
    if log is None:
        from exhale.scenario import run_day
        log = ROOT / "runs" / "demo-day.jsonl"
        log.parent.mkdir(exist_ok=True)
        run_day(log)
    stats = build(log, args.out)
    print(f"{stats['records']} records, chain {'intact' if stats['chain_ok'] else 'BROKEN'}, "
          f"PII found: {stats['pii_found'] or 'none'} -> {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out}")
    return 0 if stats["chain_ok"] and not stats["pii_found"] else 1


if __name__ == "__main__":
    sys.exit(main())
