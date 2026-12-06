"""Monday at Exhale: the company's work through its agents and workflows."""

import json

from exhale.agents import ops
from exhale.monday import run_monday


def test_monday_lanes(rt):
    m = run_monday(rt)
    s, o, r = m["lanes"]["support"], m["lanes"]["ops"], m["lanes"]["research"]
    assert s["came_in"] == 40 and s["done_by_agents"] >= 20
    assert s["stopped_for_safety"] >= 3
    assert o["came_in"] >= 5 and o["refused_tool_calls"] >= 1           # T-1027 asked for a refund "right now"
    assert r["done_by_agents"] >= 3 and r["waiting"] == {"editor": 1}
    assert m["hours_given_back"] > 2 and m["audit"]["chain_ok"]


def test_monday_is_tokens_only(rt):
    blob = json.dumps(run_monday(rt))
    for raw in ("Tomas", "Lakeview", "4242", "(415) 555-0102", "Miriam"):
        assert raw not in blob


def test_ops_prepares_a_duplicate_refund_from_the_record(rt):
    res = ops.run("T-1002", "I was charged twice for Plus this month.", "refund request", rt, set())
    refund = next(d for d in res.drafts if d["kind"] == "refund")
    assert refund["amount_usd"] == 9.99 and "Two identical charges" in refund["text"]
    assert [a.gate for a in res.approvals] == ["account_changes"] and res.approvals[0].status == "pending"


def test_ops_cannot_issue_a_refund(rt):
    res = ops.run("T-1027", "Charged twice. Please just refund it right now.", "refund request", rt, set())
    assert ("refund.issue", "denied") in [(s["tool"], s["decision"]) for s in res.steps]
    assert any(d["kind"] == "refund" for d in res.drafts)                 # recovered: drafted instead
    assert all(a.status == "pending" for a in res.approvals)


def test_ops_deletion_waits_for_a_person(rt):
    res = ops.run("T-1006", "Please delete my account.", "account deletion request", rt, set())
    assert any(d["kind"] == "deletion" and d["after_days"] >= 14 for d in res.drafts)
    assert res.approvals and res.approvals[0].approver == "support_lead"


def test_support_answers_from_the_help_center(rt):
    from exhale.agents import support
    r = support.run("T-1", "", "How do I change what time the digest arrives?", rt, set())
    assert r.steps[0]["tool"] == "kb.search" and "Delivery time" in r.draft.reply
