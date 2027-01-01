"""The demo page shows what the code did, and the build stops if the story stops being true."""

import json

import pytest

from exhale import showcase
from exhale.llm import OfflineBackend
from exhale.replay import RecordingBackend, ReplayBackend
from exhale.runtime import Runtime
from exhale.workflows import support_triage


def test_four_workflows_match_the_page():
    d = showcase.build(OfflineBackend())
    assert d["question"]["reply"] and d["question"]["hidden"] >= 1
    assert d["refund"]["bill"] == "Dec 1 $9.99, Dec 1 $9.99"   # from the record, not from Claude
    assert d["refund"]["amount"] == "9.99" and d["refund"]["approver"] == "support_lead"
    assert "crisis" in d["crisis"]["flags"] and any("988" in r for r in d["crisis"]["resources"])
    assert d["feedback"]["approver"] == "editor" and len(d["feedback"]["topics"]) >= 3
    assert d["question"]["notice"] == d["refund"]["notice"] == support_triage.AI_NOTICE
    assert d["source"]["claude"] is False   # the page must say that no model answered


def test_claude_is_never_offered_a_tool_that_sends_or_pays():
    d = showcase.build(OfflineBackend())
    for name in ("question", "refund", "feedback"):
        assert not any(w in " ".join(d[name]["claude"]["can"]) for w in ("send", "issue", "publish"))


def test_the_build_stops_if_the_refund_is_not_held(monkeypatch):
    real = support_triage.triage

    def no_approval(ticket, rt):
        o = real(ticket, rt)
        o.approval_ids = []
        return o
    monkeypatch.setattr(support_triage, "triage", no_approval)
    with pytest.raises(ValueError, match="support lead"):
        showcase.build(OfflineBackend())


def test_a_recording_replays_and_a_missing_answer_stops_the_build(tmp_path):
    rec = RecordingBackend(OfflineBackend())
    want = showcase.build(rec)
    path = tmp_path / "demo.jsonl"
    rec.save(path, Runtime(backend=rec, audit_path=tmp_path / "a.jsonl").known_values, "claude-opus-5-5")
    got = showcase.build(ReplayBackend(path))
    assert got["source"]["claude"] is True and got["source"]["model"] == "claude-opus-5-5"
    assert {k: v for k, v in got.items() if k != "source"} == {k: v for k, v in want.items() if k != "source"}
    path.write_text("".join(path.read_text().splitlines(keepends=True)[1:]))
    with pytest.raises(ValueError, match="recording"):
        showcase.build(ReplayBackend(path))


def test_page_embeds_the_data_safely():
    html = showcase.page()
    assert "__DEMO_DATA__" not in html and '"amount": "9.99"' in html
    json.loads(html.split('id="data">', 1)[1].split("</script>", 1)[0])


def test_the_saved_answers_match_the_current_prompts_and_say_where_they_came_from():
    d = showcase.build()
    assert d["source"]["claude"] and d["source"]["session"]   # Claude Code session, not the API
    assert "[SIBLING_1]" not in d["question"]["reply"]


def test_a_customer_who_replies_person_gets_a_person(tmp_path):
    rt = Runtime(backend=OfflineBackend(), audit_path=tmp_path / "a.jsonl")
    o = support_triage.triage({"id": "T-1", "subject": "Re: Care circle", "body": "person."}, rt)
    assert o.route == "human_queue" and o.owner == "support_lead" and not o.steps and o.notice is None
