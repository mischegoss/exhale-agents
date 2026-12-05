import json

import pytest

from exhale.audit import AuditLog, AuditRecord, PIIInAuditRecord


def test_append_and_verify_chain(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    for i in range(3):
        log.append(AuditRecord(agent="offload", action=f"run{i}"))
    assert log.verify() == (True, "ok")
    recs = log.records()
    assert recs[1]["prev_hash"] == recs[0]["hash"]


def test_tampering_is_detected(tmp_path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    log.append(AuditRecord(agent="support", action="ticket.triage", decision="blocked"))
    log.append(AuditRecord(agent="support", action="ticket.triage"))
    lines = p.read_text().splitlines()
    rec = json.loads(lines[0])
    rec["decision"] = "auto"                      # someone tries to rewrite history
    lines[0] = json.dumps(rec, sort_keys=True)
    p.write_text("\n".join(lines) + "\n")
    ok, why = AuditLog(p).verify()
    assert not ok and "modified" in why


def test_deleting_a_record_is_detected(tmp_path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    for i in range(3):
        log.append(AuditRecord(agent="x", action=str(i)))
    lines = p.read_text().splitlines()
    p.write_text(lines[0] + "\n" + lines[2] + "\n")
    assert not AuditLog(p).verify()[0]


@pytest.mark.parametrize("leak", ["call 415-555-0199", "jo@example.net", "SSN 123-45-6789", "card ending 4242"])
def test_audit_rejects_raw_pii(tmp_path, leak):
    log = AuditLog(tmp_path / "a.jsonl")
    with pytest.raises(PIIInAuditRecord):
        log.append(AuditRecord(agent="x", action="y", notes=leak))
    assert log.records() == []


def test_audit_rejects_known_names(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl", known_values=["Miriam Reyes"])
    with pytest.raises(PIIInAuditRecord):
        log.append(AuditRecord(agent="x", action="y", notes="for Miriam Reyes"))


def test_tokens_are_allowed(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    log.append(AuditRecord(agent="x", action="y", redaction_tokens=["[PARENT_1]", "[PARENT_1_PHONE]"]))
