import pytest

from exhale import DATA_DIR
from exhale.agents import supervisor
from exhale.policy import PolicyViolation, agent_policy
from exhale.trace import PIIInTrace, Tracer

REQUEST = (DATA_DIR / "mixed_request.txt").read_text()


def test_routes_each_part_to_one_agent(rt):
    res = supervisor.run(REQUEST, rt)
    assert [r["agent"] for r in res.routes] == ["admin", "offload", "support", "support"]


def test_each_agent_sees_only_its_part(rt):
    supervisor.run(REQUEST, rt)
    by_agent = {}
    for t in rt.gateway.transcript:
        if "user" in t:
            by_agent.setdefault(t["agent"], "")
            by_agent[t["agent"]] += t["user"]
    assert "charged twice" not in by_agent["offload"] and "MRI" not in by_agent["offload"]
    assert "milk" not in by_agent["support"]


def test_every_record_shares_one_trace(rt):
    res = supervisor.run(REQUEST, rt)
    recs = rt.audit.records()
    assert len(recs) == 6 and {r["trace_id"] for r in recs} == {res.trace.trace_id}
    assert rt.audit.trace_id == ""          # reset after the run


def test_downstream_gates_still_apply(rt):
    supervisor.run(REQUEST, rt)
    gates = {a.gate for a in rt.queue.pending()}
    assert {"outbound_documents", "care_circle_messages", "account_changes"} <= gates


def test_crisis_stops_at_the_front_door(rt):
    res = supervisor.run("I can't go on like this. Also buy milk.", rt)
    assert res.status == "blocked" and res.routes == [] and res.resources
    assert rt.gateway.transcript == []


def test_supervisor_cannot_hand_off_to_unlisted_agent():
    with pytest.raises(PolicyViolation):
        agent_policy("supervisor").require_tool("handoff.payments")


def test_trace_refuses_raw_pii():
    tr = Tracer(known_values=["Miriam Reyes"])
    with pytest.raises(PIIInTrace):
        with tr.span("x", "Supervisor", note="for Miriam Reyes"):
            pass


def test_trace_renders_tree_and_mermaid(rt):
    res = supervisor.run(REQUEST, rt)
    assert "Admin: part 1" in res.trace.tree()
    m = res.trace.mermaid()
    assert m.startswith("sequenceDiagram") and "Approval_queue" in m
