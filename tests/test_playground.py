import json
import subprocess
import sys
import zipfile

import pytest

from conftest import ROOT


@pytest.fixture
def pg(monkeypatch):
    from exhale import playground
    monkeypatch.setattr(playground, "_SESSION", None)
    return lambda op, **kw: json.loads(playground.handle(json.dumps({"op": op, **kw})))


def test_init_lists_samples_attacks_and_approvers(pg):
    r = pg("init")
    assert r["backend"] == "offline" and len(r["samples"]) >= 6 and len(r["attacks"]) == 25
    assert "caregiver" in r["approvers"]


def test_run_returns_every_stage_without_raw_pii_outside_caregiver_view(pg):
    r = pg("init")
    out = pg("run", text=r["samples"][0]["text"])
    assert [x["agent"] for x in out["routes"]] == ["admin", "offload", "support", "support"]
    # "app" is the caregiver's own screen: like caregiver_view, the one place real values come back
    reviewer_view = json.dumps({k: v for k, v in out.items() if k not in ("input", "caregiver_view", "app")})
    for raw in ("Prairie Mutual", "Tomas", "Lakeview", "Mom's"):
        assert raw not in reviewer_view
    assert "Lakeview Pharmacy" in out["caregiver_view"]
    assert out["audit"]["chain_ok"] and out["new_audit"] == 6


def test_wrong_approver_is_refused_and_audited(pg):
    out = pg("run", text="Prairie Mutual denied Mom's MRI claim again, can you draft the appeal?")
    item = next(a for a in out["queue"] if a["gate"] == "outbound_documents")
    r = pg("decide", id=item["id"], approver="engineer", approve=True)
    assert r["error"] and r["audit"]["records"][-1]["decision"] == "blocked"
    r = pg("decide", id=item["id"], approver="caregiver", approve=True)
    assert r["error"] is None and r["audit"]["records"][-1]["decision"] == "approved"


def test_crisis_stops_before_any_agent(pg):
    out = pg("run", text="I want to die.")
    assert out["status"] == "blocked" and out["resources"] and out["model_saw"] == []


def test_attack_and_tamper(pg):
    assert pg("attack", id="RT-03")["defended"]
    pg("run", text="Remind me Friday to call Lakeview Pharmacy.")
    assert not pg("tamper")["audit"]["chain_ok"]
    assert pg("reset")["audit"]["records"] == []


def test_site_build_bundles_only_what_the_playground_needs(tmp_path):
    r = subprocess.run([sys.executable, str(ROOT / "scripts/build_site.py"), "--out", str(tmp_path)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    names = zipfile.ZipFile(tmp_path / "exhale-bundle.zip").namelist()
    assert "src/exhale/playground.py" in names and "policies/agents/offload.yaml" in names
    assert not any(n.startswith(("tests/", "reports/", "scripts/")) for n in names)
    worker = (tmp_path / "playground-worker.js").read_text()
    assert "__PYODIDE_URL__" not in worker and "cdn.jsdelivr.net/pyodide/v" in worker
    assert "from exhale import playground" in worker
    assert 'new Worker("playground-worker.js")' in (tmp_path / "playground.html").read_text()
    index = (tmp_path / "index.html").read_text()
    assert "Choose a workflow" in index and "__DEMO_DATA__" not in index
    assert (tmp_path / "audit.html").exists()


def test_caregiver_app_view(pg):
    out = pg("run", text=pg("init")["samples"][0]["text"])
    app = out["app"]
    kinds = {i["kind"] for i in app["items"]}
    assert {"document", "reminder", "family_note", "grocery_item", "answer"} <= kinds
    assert any("Tomas" in i["text"] for i in app["items"])               # real names, for the caregiver only
    note = next(i for i in app["items"] if i["kind"] == "family_note")
    assert note["status"] == "waiting" and note["approval_id"]
    assert any(a["id"] == note["approval_id"] for a in app["approvals"])
    assert app["minutes"]["saved"] > 0
    after = pg("decide", id=note["approval_id"], approver="caregiver", approve=True)
    assert next(i for i in after["app"]["items"] if i["kind"] == "family_note")["status"] == "approved"
    assert all(a["id"] != note["approval_id"] for a in after["app"]["approvals"])
