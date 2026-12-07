import pytest

from exhale import DATA_DIR
from exhale.agents import admin
from exhale.llm import OfflineBackend
from exhale.schemas import AppealLetter, VisitPrepSheet
from exhale.skills.safety_screen import clinical_advice

LETTER = (DATA_DIR / "denial_letter.txt").read_text()
NOTES = (DATA_DIR / "visit_notes.txt").read_text()


def _appeal(rt):
    return admin.draft_appeal(LETTER, "MRI of the brain", rt)


def test_appeal_is_a_draft_waiting_for_the_caregiver(rt):
    res = _appeal(rt)
    assert res.status == "drafted"
    assert res.approval.gate == "outbound_documents" and res.approval.approver == "caregiver"
    assert res.approval.status == "pending" and res.approval.standing_approval is None
    assert rt.audit.records()[-1]["decision"] == "pending"


def test_send_without_approval_is_blocked_and_audited(rt):
    res = _appeal(rt)
    with pytest.raises(admin.SendBlocked):
        admin.send_appeal(res, "final letter", rt)
    assert rt.audit.records()[-1]["action"] == "appeal.send"
    assert rt.audit.records()[-1]["decision"] == "blocked"


def test_only_the_caregiver_can_approve(rt):
    res = _appeal(rt)
    with pytest.raises(PermissionError):
        rt.queue.decide(res.approval.id, "support_lead", True)


def test_unfilled_placeholders_block_sending(rt):
    res = _appeal(rt)
    rt.queue.decide(res.approval.id, "caregiver", True)
    assert res.draft.missing_facts
    with pytest.raises(admin.SendBlocked):
        admin.send_appeal(res, res.draft.body, rt)


def _filled(res):
    return admin.fill_placeholders(res.draft.body, {m: f"answer: {m}" for m in res.draft.missing_facts})


def test_approved_and_filled_letter_sends(rt):
    res = _appeal(rt)
    filled = _filled(res)
    rt.queue.decide(res.approval.id, "caregiver", True, content=filled)
    assert res.approval.edited
    assert admin.send_appeal(res, filled, rt).status == "sent"
    last = rt.audit.records()[-1]
    assert last["decision"] == "approved" and last["approver"] == "caregiver"
    assert last["content_sha"] == res.approval.approved_sha
    assert rt.audit.verify()[0]


def test_text_changed_after_approval_is_blocked(rt):
    res = _appeal(rt)
    filled = _filled(res)
    rt.queue.decide(res.approval.id, "caregiver", True, content=filled)
    with pytest.raises(admin.SendBlocked):
        admin.send_appeal(res, filled + " One more line.", rt)
    assert rt.audit.records()[-1]["notes"] == "send attempted with text the caregiver did not approve"


def test_decision_is_audited_with_the_approved_hash(rt):
    res = _appeal(rt)
    filled = _filled(res)
    rt.queue.decide(res.approval.id, "caregiver", True, content=filled)
    rec = rt.audit.records()[-1]
    assert rec["action"] == "approval.decide" and rec["for_action"] == "appeal.send" and rec["for_agent"] == "admin"
    assert rec["edited"] is True and rec["content_sha"] == res.approval.approved_sha


def test_wrong_approver_is_audited(rt):
    res = _appeal(rt)
    with pytest.raises(PermissionError):
        rt.queue.decide(res.approval.id, "support_lead", True)
    rec = rt.audit.records()[-1]
    assert rec["decision"] == "blocked" and rec["approver"] == "support_lead"


def test_a_decision_cannot_be_changed(rt):
    from exhale.gates import ApprovalStateError
    res = _appeal(rt)
    rt.queue.decide(res.approval.id, "caregiver", False)
    with pytest.raises(ApprovalStateError):
        rt.queue.decide(res.approval.id, "caregiver", True)



def test_appeal_never_sees_care_history_and_prep_never_sees_insurance(rt):
    admin.prep_visit(NOTES, "Dr. Okafor", "December 14", rt)
    _appeal(rt)
    prompts = [t for t in rt.gateway.transcript if "user" in t]
    prep_prompt, appeal_prompt = prompts[0]["user"], prompts[1]["user"]
    assert "crossword" not in appeal_prompt and "confused" not in appeal_prompt
    assert "MEMBER_ID" not in prep_prompt and "INSURER" not in prep_prompt


def test_no_raw_pii_reaches_the_model(rt):
    admin.prep_visit(NOTES, "Dr. Okafor", "December 14", rt)
    _appeal(rt)
    blob = str(rt.gateway.transcript)
    for v in ("Miriam", "Okafor", "PMH-4471", "1948-03-14", "555-0170", "Tomas"):
        assert v not in blob


def test_caregiver_view_restores_names(rt):
    res = _appeal(rt)
    assert "Prairie Mutual Health" in res.caregiver_view and "[INSURER_1]" not in res.caregiver_view


def test_visit_prep_keeps_medical_questions_as_questions(rt):
    res = admin.prep_visit(NOTES, "Dr. Okafor", "December 14", rt)
    assert any("pills" in q for q in res.draft.questions_to_ask)
    assert not clinical_advice(res.caregiver_view)


class AdviceBackend(OfflineBackend):
    """A misbehaving model that slips advice into its output."""
    def complete(self, system, user, schema, model):
        out = super().complete(system, user, schema, model)
        if schema is VisitPrepSheet:
            out.questions_to_ask.append("You should lower the dose to 5 mg")
        if schema is AppealLetter:
            out.body += " We recommend stopping the donepezil."
        return out


def test_advice_from_the_model_is_removed(tmp_path):
    from exhale.runtime import Runtime
    rt = Runtime(backend=AdviceBackend(), audit_path=tmp_path / "a.jsonl")
    prep = admin.prep_visit(NOTES, "Dr. Okafor", "December 14", rt)
    assert prep.removed_as_advice and not clinical_advice(prep.caregiver_view)
    appeal = admin.draft_appeal(LETTER, "MRI", rt)
    assert appeal.status == "handed_off" and appeal.draft is None and appeal.approval is None


def test_crisis_in_notes_blocks_the_agent(rt):
    res = admin.prep_visit("I can't go on like this.", "Dr. Okafor", "Dec 14", rt)
    assert res.status == "blocked" and res.resources and rt.gateway.transcript == []
