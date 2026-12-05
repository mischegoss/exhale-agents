import json
import re
import subprocess
import sys

from conftest import ROOT


def _build(tmp_path):
    out = tmp_path / "index.html"
    r = subprocess.run([sys.executable, str(ROOT / "scripts/build_audit_viewer.py"), "--out", str(out)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    return out.read_text()


def _data(page):
    return json.loads(re.search(r"const RECORDS = (\[.*?\]);\n", page, re.S).group(1))


def test_viewer_is_self_contained_and_pii_free(tmp_path):
    page = _build(tmp_path)
    assert "<script src" not in page and "https://cdn" not in page      # no external code
    for raw in ("Miriam", "Tomas", "Lakeview", "555-0117", "PMH-4471", "dana.reyes"):
        assert raw not in page
    stats = json.loads(re.search(r"const STATS = (\{.*?\});\n", page).group(1))
    assert stats["chain_ok"] and stats["pii_found"] == []


def test_viewer_embeds_the_exact_hashed_bytes(tmp_path):
    import hashlib
    prev = "0" * 64
    for r in _data(_build(tmp_path)):
        assert r["prev_hash"] == prev
        assert hashlib.sha256((prev + r["canonical"]).encode()).hexdigest() == r["hash"]
        prev = r["hash"]


def test_demo_day_covers_every_decision(tmp_path):
    decisions = {json.loads(r["canonical"])["decision"] for r in _data(_build(tmp_path))}
    assert {"auto", "pending", "blocked", "approved"} <= decisions
