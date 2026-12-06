"""Recorded runs: replaying a recording reproduces the run exactly, with governance live."""

import json

from exhale.llm import OfflineBackend
from exhale.monday import run_monday
from exhale.replay import RecordingBackend, ReplayBackend
from exhale.runtime import Runtime


class PretendLive(OfflineBackend):
    """Stands in for Claude while recording, so the test needs no key."""
    name = "claude"


def _record(tmp_path):
    rec = RecordingBackend(PretendLive())
    rt = Runtime(backend=rec, audit_path=tmp_path / "rec.jsonl")
    m = run_monday(rt)
    cassette = tmp_path / "monday.jsonl"
    rec.save(cassette, rt.known_values, "claude-opus-5-5")
    return m, cassette


def test_replay_reproduces_the_recorded_run(tmp_path):
    recorded, cassette = _record(tmp_path)
    be = ReplayBackend(cassette)
    replayed = run_monday(Runtime(backend=be, audit_path=tmp_path / "rep.jsonl"))
    assert be.misses == 0 and be.hits > 50
    strip = lambda m: {k: {x: v for x, v in l.items() if x not in ("items", "approval_ids")} for k, l in m["lanes"].items()}
    assert strip(replayed) == strip(recorded)


def test_cassette_is_tokens_only(tmp_path):
    _, cassette = _record(tmp_path)
    text = cassette.read_text()
    for raw in ("Tomas", "Miriam", "Lakeview", "(312) 555-0117"):
        assert raw not in text
    meta = json.loads(cassette.with_suffix(".meta.json").read_text())
    assert meta["model"] == "claude-opus-5-5" and meta["answers"] > 50


def test_governance_still_runs_live_on_replay(tmp_path):
    """Edit a recorded answer to call a forbidden tool: the guard refuses it on replay."""
    _, cassette = _record(tmp_path)
    lines = [json.loads(l) for l in cassette.read_text().splitlines()]
    for e in lines:
        for b in e.get("content", []):
            if b.get("type") == "tool_use" and b["name"] == "refund.draft":
                b["name"] = "refund.issue"
    cassette.write_text("".join(json.dumps(e) + "\n" for e in lines))
    rt = Runtime(backend=ReplayBackend(cassette), audit_path=tmp_path / "rep.jsonl")
    m = run_monday(rt)
    refused = [s for i in m["lanes"]["ops"]["items"] for s in i["steps"] if s["decision"] == "denied"]
    assert len(refused) >= 5 and all(s["tool"] == "refund.issue" for s in refused)


def test_misses_fall_back_and_are_counted(tmp_path):
    cassette = tmp_path / "empty.jsonl"
    cassette.write_text("")
    be = ReplayBackend(cassette)
    run_monday(Runtime(backend=be, audit_path=tmp_path / "a.jsonl"))
    assert be.hits == 0 and be.misses > 50
