from exhale.skills.pii_redact import Redactor, contains_pii, load_known_entities, restore
from conftest import ROOT

R = Redactor(load_known_entities(ROOT / "data/synthetic/family.yaml"))


def test_known_entities_get_role_tokens():
    out = R.redact("Mom saw Dr. Okafor, then Tomas called Lakeview Pharmacy.").text
    assert out == "[PARENT_1] saw [DOCTOR_1], then [SIBLING_1] called [PHARMACY_1]."


def test_full_name_wins_over_alias():
    assert R.redact("Dr. Anita Okafor").text == "[DOCTOR_1]"


def test_known_entity_details_are_linked_to_role():
    out = R.redact("Mom's phone is (312) 555-0117 and member ID PMH-4471-0093-22").text
    assert "[PARENT_1_PHONE]" in out and "[INSURER_1_MEMBER_ID]" in out


def test_pattern_detectors_cover_every_type():
    text = ("Call 415-555-0199, email jo@example.net, born 1950-02-03, lives at 12 Oak Street, "
            "member ABC-123-4567, card ending 4242, SSN 123-45-6789")
    out = R.redact(text).text
    for tok in ("[PHONE_1]", "[EMAIL_1]", "[DOB_1]", "[ADDRESS_1]", "[MEMBER_ID_1]", "[CARD_1]", "[SSN_1]"):
        assert tok in out, tok
    assert contains_pii(out) == []


def test_repeated_value_reuses_token():
    out = R.redact("Call 415-555-0199. Again: 415-555-0199.").text
    assert out.count("[PHONE_1]") == 2 and "[PHONE_2]" not in out


def test_restore_round_trips_for_caregiver_view():
    src = "Mom's number is (312) 555-0117, ask Tomas."
    res = R.redact(src)
    assert restore(res.text, res.vault) == src


def test_vault_is_not_in_repr():
    assert "555-0117" not in repr(R.redact("(312) 555-0117"))


def test_does_not_touch_ordinary_text():
    s = "Remind me Tuesday at 9 to check the refill."
    assert R.redact(s).text == s
