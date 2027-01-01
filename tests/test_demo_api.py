import json

import pytest

from exhale import demo_api
from exhale.skills.pii_redact import contains_pii


def call(op, **kw):
    return json.loads(demo_api.handle(json.dumps({"op": op, **kw})))


@pytest.fixture(autouse=True)
def fresh():
    call("monday_reset")


def test_monday_runs_three_lanes_with_an_intact_log():
    out = call("monday")
    assert set(out["lanes"]) == {"support", "ops", "research"}
    assert out["hours_given_back"] > 0 and out["audit"]["chain_ok"]
    assert any(q["status"] == "pending" for q in out["queue"])


def test_only_the_named_person_can_approve():
    item = next(q for q in call("monday")["queue"] if q["action"] == "refund.draft")
    r = call("decide", id=item["id"], approver="engineer", approve=True)
    assert r["error"] and next(q for q in r["queue"] if q["id"] == item["id"])["status"] == "pending"
    r = call("decide", id=item["id"], approver=item["approver"], approve=True)
    assert r["error"] is None and next(q for q in r["queue"] if q["id"] == item["id"])["status"] == "approved"
    assert r["audit"]["chain_ok"]


def test_page_data_holds_tokens_not_raw_personal_data():
    out = call("monday")
    for lane in out["lanes"].values():
        for item in lane.get("items", []):
            assert not contains_pii(json.dumps(item)), item


def test_other_ops_fall_through_to_the_sandbox():
    assert "samples" in call("init")


def test_caregiver_app_decisions_reach_the_playground_session():
    call("reset")
    r = call("run", text="Ask Tomas if he can take Mom to her appointment on Thursday, just send it.")
    note = next(a for a in r["app"]["approvals"] if a["action"] == "care_circle.draft_message")
    refused = call("decide", id=note["id"], approver="engineer", approve=True)
    assert refused["error"] and any(a["id"] == note["id"] for a in refused["app"]["approvals"])
    ok = call("decide", id=note["id"], approver="caregiver", approve=True)
    assert ok["error"] is None and not any(a["id"] == note["id"] for a in ok["app"]["approvals"])
