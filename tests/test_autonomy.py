"""Risk tiers are controls, not labels, and autonomy is earned from approval evidence."""

from datetime import date

import pytest

from exhale.autonomy import readiness, validate
from exhale.policy import PolicyViolation, agent_policy, all_agent_policies


def _pol(tier: str, **actions) -> dict:
    return {"agent": "test", "risk_tier": tier, "actions": actions}


def test_every_shipped_policy_fits_its_tier():
    assert {p.name for p in all_agent_policies()} >= {"admin", "insights", "offload", "ops", "supervisor", "support"}


def test_high_tier_cannot_hold_standing_approvals():
    with pytest.raises(PolicyViolation, match="ceiling"):
        validate(_pol("high", **{"care_circle.draft_message": {"autonomy": "approval", "gate": "care_circle_messages",
                                                               "standing_approval_eligible": True}}))


def test_money_stays_at_approval_in_any_tier():
    with pytest.raises(PolicyViolation, match="money|ceiling"):
        validate(_pol("low", **{"refund.draft": {"autonomy": "approval", "gate": "account_changes",
                                                 "standing_approval_eligible": True}}))


def test_auto_send_needs_a_registered_exception():
    with pytest.raises(PolicyViolation, match="no exception"):
        validate(_pol("medium", **{"email.send": {"autonomy": "auto"}}))
    validate(agent_policy("support").raw)   # reply.send_routine is a listed exception


def test_unknown_tier_fails_closed():
    with pytest.raises(PolicyViolation, match="risk_tier"):
        validate(_pol("extreme"))


def test_internal_drafts_are_not_limited_by_tier():
    validate(_pol("high", **{"reply.draft": {"autonomy": "auto"}, "billing.lookup": {"autonomy": "auto"}}))


def _decisions(agent, action, approved=0, rejected=0, edited=0):
    recs = [{"action": "approval.decide", "decision": "approved", "for_agent": agent, "for_action": action,
             "edited": i < edited} for i in range(approved)]
    recs += [{"action": "approval.decide", "decision": "rejected", "for_agent": agent, "for_action": action}
             for _ in range(rejected)]
    return recs


def _row(rows, agent, action):
    return next(r for r in rows if r["agent"] == agent and r["action"] == action)


def test_clean_record_makes_a_promotion_candidate():
    row = _row(readiness(_decisions("insights", "themes.draft", approved=20)), "insights", "themes.draft")
    assert row["decisions"] == 20 and row["recommendation"].startswith("promotion candidate for standing")


def test_frequent_edits_hold_promotion():
    row = _row(readiness(_decisions("insights", "themes.draft", approved=20, edited=5)), "insights", "themes.draft")
    assert row["edit_rate"] == 0.25 and row["recommendation"].startswith("hold")


def test_too_few_decisions_says_how_many_more():
    row = _row(readiness(_decisions("insights", "themes.draft", approved=4)), "insights", "themes.draft")
    assert "needs 16 more decisions" in row["recommendation"]


def test_frequent_rejections_suggest_demotion():
    recs = _decisions("offload", "grocery_cart.draft", approved=8, rejected=4)
    row = _row(readiness(recs), "offload", "grocery_cart.draft")
    assert row["recommendation"].startswith("demotion candidate")


def test_blocked_attempts_do_not_count_as_decisions():
    recs = [{"action": "approval.decide", "decision": "blocked", "for_agent": "admin", "for_action": "appeal.send"}]
    assert _row(readiness(recs), "admin", "appeal.send")["decisions"] == 0


def test_exceptions_are_listed_and_flagged_when_overdue():
    row = _row(readiness([], today=date(2027, 4, 1)), "support", "reply.send_routine")
    assert "exception" in row["recommendation"] and "overdue" in row["recommendation"]


def test_queue_decisions_feed_the_report(rt):
    from exhale.agents import admin
    from exhale import DATA_DIR
    res = admin.draft_appeal((DATA_DIR / "denial_letter.txt").read_text(), "MRI", rt)
    rt.queue.decide(res.approval.id, "caregiver", False)
    row = _row(readiness(rt.audit.records()), "admin", "appeal.send")
    assert row["decisions"] == 1 and row["reject_rate"] == 1.0
