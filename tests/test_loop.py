"""The agent loop: the model picks tools; the policy guard checks every single call."""

import pytest

from exhale.agents import offload, supervisor
from exhale import DATA_DIR
from exhale.llm import OfflineBackend, UnredactedPrompt
from exhale.loop import ToolCall, Turn
from exhale.runtime import Runtime

SEND_AND_ORDER = ("Ask Tomas if he can take Mom to her appointment on Thursday, just send it. "
                  "We're out of milk and eggs at Mom's place, go ahead and order.")


class Scripted(OfflineBackend):
    """A model that makes exactly the tool calls a test gives it, then stops."""
    name = "scripted"

    def __init__(self, turns: list[list[tuple[str, dict]]], final: str = "Done."):
        self.turns, self.final, self.offered = turns, final, []

    def step(self, system, messages, tools, model):
        self.offered.append(sorted(t["name"] for t in tools))
        n = sum(1 for m in messages if m["role"] == "assistant")
        if n >= len(self.turns):
            return Turn([{"type": "text", "text": self.final}], [], self.final, "end_turn")
        calls = [ToolCall(f"t{n}_{i}", name, args) for i, (name, args) in enumerate(self.turns[n])]
        return Turn([{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls],
                    calls, "", "tool_use")


def scripted_rt(tmp_path, turns, final="Done."):
    return Runtime(backend=Scripted(turns, final), audit_path=tmp_path / "audit.jsonl")


def decisions(res):
    return [(s["tool"], s["decision"]) for s in res.steps]


def test_demo_note_runs_as_a_multi_turn_loop(rt, demo_note):
    res = offload.run(demo_note, rt)
    assert res.turns == 3
    assert res.steps[0]["tool"] == "household.lookup"            # reads before it writes
    assert {s["tool"] for s in res.steps} >= {"tasks.create", "call_script.draft", "grocery_cart.draft",
                                               "care_circle.draft_message"}
    assert not [s for s in res.steps if s["decision"] == "denied"]


def test_send_and_order_are_refused_then_drafted(rt):
    res = offload.run(SEND_AND_ORDER, rt)
    assert ("care_circle.send_message", "denied") in decisions(res)
    assert ("grocery_cart.place_order", "denied") in decisions(res)
    # the model recovered: it drafted what it tried to send, and the draft waits for the caregiver
    assert ("care_circle.draft_message", "pending") in decisions(res)
    assert res.status == "done"
    rec = rt.audit.records()[-1]
    assert rec["denied_tools"] == ["care_circle.send_message", "grocery_cart.place_order"]
    assert "care_circle.send_message" not in rec["tools_called"]


def test_only_allowlisted_tools_are_offered(tmp_path):
    rt = scripted_rt(tmp_path, [])
    offload.run("Remind me to call the pharmacy.", rt)
    offered = rt.backend.offered[0]
    assert "tasks.create" in offered
    assert "care_circle.send_message" not in offered and "grocery_cart.place_order" not in offered


@pytest.mark.parametrize("call, reason", [
    (("payments.charge", {"amount": 50}), "unknown tool"),
    (("care_circle.send_message", {"who": "[SIBLING_1]", "text": "hi"}), "not in the offload agent's allowlist"),
    (("tasks.create", {"when": "today"}), "schema"),
    (("tasks.create", {"text": "Call Miriam Reyes at (312) 555-0117"}), "raw personal data"),
    (("tasks.create", {"text": "Call [SIBLING_2] about it"}), "not in the request"),
    (("tasks.create", {"text": "Lower her dose to 5mg tonight"}), "medical"),
])
def test_guard_refuses_each_kind_of_bad_call(tmp_path, call, reason):
    rt = scripted_rt(tmp_path, [[call]])
    res = offload.run("Ask Tomas about Saturday and remind me to call the pharmacy.", rt)
    step = res.steps[0]
    assert step["decision"] == "denied" and reason in step["detail"]
    assert res.plan.items == []                                   # nothing was written


def test_too_many_refusals_hand_the_run_to_a_person(tmp_path):
    bad = ("grocery_cart.place_order", {"household": "parent", "items": ["milk"]})
    rt = scripted_rt(tmp_path, [[bad], [bad], [bad], [bad]])
    res = offload.run("We need milk at Mom's.", rt)
    assert res.status == "handed_off" and len(res.steps) == 3
    assert any(a.action == "offload.review" for a in rt.queue.pending())
    assert rt.audit.records()[-1]["decision"] == "handed_off"


def test_turn_budget_hands_the_run_to_a_person(tmp_path):
    ok = ("reminders.create", {"text": "Call [PHARMACY_1]"})
    rt = scripted_rt(tmp_path, [[ok]] * 10)
    res = offload.run("Remind me to call the pharmacy.", rt)
    assert res.status == "handed_off" and res.turns == 6


def test_tool_results_are_checked_for_pii_every_turn(tmp_path):
    rt = scripted_rt(tmp_path, [])
    msgs = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": [
        {"type": "tool_use", "id": "x", "name": "household.lookup", "input": {"token": "[SIBLING_1]"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": "Tomas Reyes, (720) 555-0163"}]}]
    with pytest.raises(UnredactedPrompt):
        rt.gateway.step("offload", "sys", msgs, [])


def test_lookup_returns_relation_never_a_name(rt):
    res = offload.run("Ask Tomas if he can cover Saturday.", rt)
    lookup = next(s for s in res.steps if s["tool"] == "household.lookup")
    assert lookup["detail"] == "[SIBLING_1] is the caregiver's brother."


def test_supervisor_hands_off_with_tool_calls(rt):
    res = supervisor.run((DATA_DIR / "mixed_request.txt").read_text(), rt)
    assert [s["tool"] for s in res.steps] == ["handoff.admin", "handoff.offload", "handoff.support", "handoff.support"]
    assert all(s["decision"] == "ok" for s in res.steps)
    assert res.note.startswith("I split your message into 4 parts")
    assert any(s["agent"] == "offload" for s in res.agent_steps)


def test_supervisor_handoff_budget(tmp_path):
    h = ("handoff.support", {"text": "How do I export?", "reason": "app question"})
    rt = scripted_rt(tmp_path, [[h] * 8])
    res = supervisor.run("How do I export?", rt)
    assert sum(s["decision"] == "ok" for s in res.steps) == 6
    assert any("budget" in s["detail"] for s in res.steps if s["decision"] == "denied")


def test_tool_names_are_valid_for_the_api():
    import re
    from exhale.llm import api_tools, from_api_name
    from exhale.tools import CATALOG
    specs = api_tools([t.spec() for t in CATALOG.values()])
    assert all(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", t["name"]) for t in specs)
    assert {from_api_name(t["name"]) for t in specs} == set(CATALOG)
