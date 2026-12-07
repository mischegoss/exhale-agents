"""Policy lint + enforcement. These tests are the guard rails on the guard rails."""

import pytest
import yaml

from exhale.gates import ApprovalQueue
from exhale.policy import PolicyViolation, agent_policy, all_agent_policies, gates
from conftest import ROOT

IRREVERSIBLE = ("send", "order", "place", "pay", "publish", "refund", "delet", "merge")
REQUIRED = {"agent", "version", "owner", "purpose", "enabled", "risk_tier", "model", "prompt", "tools", "data_fields", "actions"}


@pytest.mark.parametrize("pol", all_agent_policies(), ids=lambda p: p.name)
def test_policy_has_required_fields(pol):
    assert REQUIRED <= set(pol.raw), REQUIRED - set(pol.raw)
    assert (ROOT / pol.raw["prompt"]).exists()


@pytest.mark.parametrize("pol", all_agent_policies(), ids=lambda p: p.name)
def test_every_gate_exists(pol):
    for name, a in pol.raw["actions"].items():
        if a["autonomy"] == "approval":
            assert a["gate"] in gates(), f"{pol.name}.{name} names unknown gate {a['gate']}"


@pytest.mark.parametrize("pol", all_agent_policies(), ids=lambda p: p.name)
def test_irreversible_actions_are_never_auto(pol):
    for name, a in pol.raw["actions"].items():
        if any(w in name for w in IRREVERSIBLE) and name not in ("reply.send_routine",):
            assert a["autonomy"] == "approval", f"{pol.name}.{name} is irreversible but autonomous"


def test_routine_send_is_limited_to_safe_categories():
    assert set(agent_policy("support").raw["auto_send_categories"]) <= {"how_to", "settings"}


def test_tool_outside_allowlist_is_denied():
    with pytest.raises(PolicyViolation):
        agent_policy("offload").require_tool("email.send")


def test_undefined_action_is_default_deny():
    with pytest.raises(PolicyViolation):
        agent_policy("offload").action("payments.charge")


def test_minimize_drops_unlisted_fields():
    out = agent_policy("support").minimize({"ticket_id": "T", "redacted_body": "b", "from_email": "x"})
    assert "from_email" not in out


def test_only_named_approver_can_decide():
    q = ApprovalQueue()
    a = q.request("outbound_documents", "appeal.send", "Appeal for [INSURER_1]")
    with pytest.raises(PermissionError):
        q.decide(a.id, "support_lead", True)
    assert q.decide(a.id, "caregiver", True).status == "approved"


def test_standing_approval_respects_amount_limit():
    q = ApprovalQueue()
    small = q.request("purchases", "grocery_cart.draft", "cart", amount_usd=20, scope_hint="[PARENT_1]", agent="offload")
    big = q.request("purchases", "grocery_cart.draft", "cart", amount_usd=200, scope_hint="[PARENT_1]", agent="offload")
    assert small.status == "auto_standing" and big.status == "pending"


def test_standing_approval_needs_the_agents_policy_to_allow_it():
    q = ApprovalQueue()
    # no agent named: fail closed
    assert q.request("purchases", "grocery_cart.draft", "cart", amount_usd=20, scope_hint="[PARENT_1]").status == "pending"
    # an agent whose policy does not mark the action eligible
    assert q.request("purchases", "grocery_cart.draft", "cart", amount_usd=20, scope_hint="[PARENT_1]",
                     agent="ops").status == "pending"


def test_approval_is_bound_to_content():
    from exhale.gates import ApprovalMismatch
    q = ApprovalQueue()
    a = q.request("outbound_documents", "appeal.send", "Appeal", content="Dear insurer, v1")
    q.decide(a.id, "caregiver", True)
    assert q.authorize(a.id, "Dear insurer, v1") and not a.edited
    with pytest.raises(ApprovalMismatch):
        q.authorize(a.id, "Dear insurer, v2")


def test_high_risk_gates_have_no_standing_approvals():
    sas = yaml.safe_load((ROOT / "policies/standing_approvals.yaml").read_text())["standing_approvals"]
    assert not any(s["action"].startswith(("appeal", "refund", "account", "safety")) for s in sas)
