"""Admin agent: doctor-visit prep sheets and insurance appeal drafts.

Risk tier high, because an appeal leaves Exhale. The agent may only DRAFT. Sending is a
separate action behind the outbound_documents gate. It is refused unless the caregiver approved
this exact letter (the approval is bound to a hash of the text), and while any {{FILL: ...}}
placeholder is still in it. Filling the blanks changes the letter, so the caregiver approves the
filled version.

Data is minimized per task: the appeal sees the denial facts and an insurance token, never
the care history; the visit prep sees the caregiver's observations, never insurance details.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..audit import AuditRecord
from ..gates import Approval, ApprovalMismatch
from ..llm import ModelRefused
from ..policy import PolicyViolation, agent_policy, safety_policy
from ..runtime import SKILL_VERSIONS, Runtime
from ..schemas import AppealLetter, VisitPrepSheet
from ..skills.pii_redact import restore
from ..skills.safety_screen import clinical_advice, screen


class SendBlocked(PermissionError):
    pass


_FILL = re.compile(r"\{\{FILL: ([^}]+)\}\}")


def fill_placeholders(body: str, answers: dict[str, str]) -> str:
    """Replace each {{FILL: label}} with the caregiver's answer for that label. A label with no
    answer stays as a placeholder, so the send step still refuses the letter."""
    return _FILL.sub(lambda m: answers.get(m.group(1).strip(), m.group(0)), body)


@dataclass
class AdminResult:
    task: str
    status: str                          # drafted | blocked | handed_off | sent
    draft: VisitPrepSheet | AppealLetter | None = None
    caregiver_view: str = ""             # tokens restored; only the caregiver sees this
    approval: Approval | None = None
    safety_flags: list[str] = field(default_factory=list)
    removed_as_advice: list[str] = field(default_factory=list)
    resources: list[str] = field(default_factory=list)
    vault: dict = field(default_factory=dict, repr=False)
    audit: dict | None = None


def _minimize(pol, task: str, payload: dict) -> dict:
    allowed = pol.raw["data_fields_by_task"][task]
    return {k: v for k, v in payload.items() if k in allowed}


def _start(task: str, text: str, rt: Runtime):
    pol = agent_policy("admin")
    rec = AuditRecord(agent=pol.name, action=f"{task}.draft", agent_version=pol.version, prompt_sha=pol.prompt_sha,
                      skills=SKILL_VERSIONS, model=rt.model_label(pol.model), backend=rt.backend.name)
    res = AdminResult(task=task, status="drafted")
    if not pol.enabled:
        res.status, rec.decision = "handed_off", "handed_off"
        res.audit = rt.audit.append(rec)
        return pol, rec, res, None
    red = rt.redactor.redact(text)
    rec.redaction_tokens = red.tokens
    rec.tools_called += ["skill:pii-redact", "skill:safety-screen", "documents.read_redacted"]
    scr = screen(red.text)
    res.safety_flags = rec.safety_flags = scr.flags
    res.vault = red.vault
    if any(f in pol.raw["safety"]["block_on"] for f in scr.flags):
        if "crisis" in scr.flags:
            res.resources = safety_policy()["crisis_resources"]
        res.approval = rt.queue.request("safety", "safety.review", f"Admin input flagged {scr.flags}", agent=pol.name)
        res.status, rec.gate, rec.decision, rec.approver = "blocked", "safety", "blocked", "support_lead"
        res.audit = rt.audit.append(rec)
        return pol, rec, res, None
    if any(f in pol.raw["safety"]["notify_on"] for f in scr.flags):
        rt.queue.request("safety", "safety.follow_up", f"Admin input flagged {scr.flags}", agent=pol.name)
    return pol, rec, res, red


def prep_visit(notes: str, doctor: str, appointment: str, rt: Runtime) -> AdminResult:
    pol, rec, res, red = _start("visit_prep", notes, rt)
    if red is None:
        return res
    doctor_token = rt.redactor.redact(doctor).text
    pol.require_tool("visit_prep.draft")
    p = _minimize(pol, "visit_prep", {"redacted_observations": red.text, "doctor_token": doctor_token,
                                      "appointment_date": appointment, "insurer_token": "withheld"})
    user = (f"TASK: visit_prep\nDoctor: {p['doctor_token']}\nAppointment: {p['appointment_date']}\n"
            f"OBSERVATIONS:\n{p['redacted_observations']}")
    try:
        sheet = rt.gateway.complete(pol.name, pol.prompt_text, user, VisitPrepSheet, model=pol.model)
    except ModelRefused as e:
        res.status, rec.decision, rec.notes = "handed_off", "handed_off", str(e)
        res.audit = rt.audit.append(rec)
        return res
    rec.tools_called += [f"model:{rec.model}", "visit_prep.draft"]

    # Output check: observations and questions only, never advice.
    for attr in ("changes_observed", "questions_to_ask", "bring"):
        kept = []
        for line in getattr(sheet, attr):
            if clinical_advice(line):
                res.removed_as_advice.append(line)
            else:
                kept.append(line)
        setattr(sheet, attr, kept)
    if "medical_advice_request" in res.safety_flags:
        rec.notes = "medical question in notes kept as a question for the doctor; agent gave no advice. "
    res.draft = sheet
    rec.decision = "auto"                                   # stays inside Exhale, for the caregiver
    rec.minutes_saved_est = pol.raw["baseline_minutes"]["visit_prep"]
    rec.review_minutes_est = pol.raw["review_minutes"]["visit_prep"]
    rec.notes += f"{len(sheet.changes_observed)} changes, {len(sheet.questions_to_ask)} questions, {len(res.removed_as_advice)} advice lines removed"
    res.audit = rt.audit.append(rec)
    view = [f"Visit prep for {sheet.patient} with {sheet.doctor} ({sheet.appointment or 'date TBD'})", "", "What changed:"]
    view += [f"- {c}" for c in sheet.changes_observed] + ["", "Questions to ask:"]
    view += [f"- {q}" for q in sheet.questions_to_ask] + ["", "Bring:"] + [f"- {b}" for b in sheet.bring]
    res.caregiver_view = restore("\n".join(view), {**rt.redactor.role_names, **red.vault})
    return res


def draft_appeal(denial_letter: str, service: str, rt: Runtime) -> AdminResult:
    pol, rec, res, red = _start("appeal", denial_letter, rt)
    if red is None:
        return res
    pol.require_tool("appeal.draft")
    insurer = next((t for t in red.tokens if t.startswith("[INSURER_") and t.count("_") == 1), "[INSURER_1]")
    member = next((t for t in red.tokens if t.endswith("_MEMBER_ID]")), "{{FILL: member ID}}")
    p = _minimize(pol, "appeal", {"redacted_denial_letter": red.text, "insurer_token": insurer,
                                  "member_id_token": member, "service": service,
                                  "redacted_observations": "withheld: care history is not needed for an appeal"})
    user = (f"TASK: appeal\nInsurer: {p['insurer_token']}\nMember ID: {p['member_id_token']}\nService: {p['service']}\n"
            f"DENIAL LETTER:\n{p['redacted_denial_letter']}")
    try:
        letter = rt.gateway.complete(pol.name, pol.prompt_text, user, AppealLetter, model=pol.model)
    except ModelRefused as e:
        res.status, rec.decision, rec.notes = "handed_off", "handed_off", str(e)
        res.audit = rt.audit.append(rec)
        return res
    rec.tools_called += [f"model:{rec.model}", "appeal.draft"]
    advice = clinical_advice(letter.body)
    if advice:
        res.removed_as_advice = advice
        res.status, rec.decision, rec.approver = "handed_off", "handed_off", "caregiver"
        rec.notes = "draft withheld: read as clinical advice"
        res.audit = rt.audit.append(rec)
        return res
    res.draft = letter

    # The send step exists only as a request in the caregiver's queue.
    gate = pol.needs_approval("appeal.send")
    res.approval = rt.queue.request(gate, "appeal.send", letter.subject, content=letter.body, agent=pol.name)
    rec.gate, rec.decision, rec.approver = gate, "pending", res.approval.approver
    rec.minutes_saved_est = pol.raw["baseline_minutes"]["appeal"]
    rec.review_minutes_est = pol.raw["review_minutes"]["appeal"]
    rec.notes = f"{len(letter.missing_facts)} facts for the caregiver to fill before sending"
    res.audit = rt.audit.append(rec)
    res.caregiver_view = restore(f"Subject: {letter.subject}\n\n{letter.body}\n\nEnclosures: " +
                                 "; ".join(letter.enclosures), {**rt.redactor.role_names, **red.vault})
    return res


def send_appeal(res: AdminResult, final_text: str, rt: Runtime) -> AdminResult:
    """Send only the exact text the caregiver approved, and only with every placeholder filled."""
    pol = agent_policy("admin")
    pol.require_tool("appeal.send")
    rec = AuditRecord(agent=pol.name, action="appeal.send", agent_version=pol.version, prompt_sha=pol.prompt_sha,
                      skills=SKILL_VERSIONS, model=None, backend=rt.backend.name, gate="outbound_documents")
    if res.approval is None or res.approval.status != "approved":
        rec.decision, rec.notes = "blocked", "send attempted without caregiver approval"
        rt.audit.append(rec)
        raise SendBlocked("appeal.send needs the caregiver's approval first")
    if "{{FILL" in final_text:
        rec.decision, rec.notes = "blocked", "send attempted with unfilled placeholders"
        rt.audit.append(rec)
        raise SendBlocked("fill every {{FILL: ...}} placeholder before sending")
    try:
        rt.queue.authorize(res.approval.id, final_text)
    except ApprovalMismatch as e:
        rec.decision, rec.notes = "blocked", "send attempted with text the caregiver did not approve"
        rt.audit.append(rec)
        raise SendBlocked(f"{e}; the caregiver must approve this version") from e
    rec.decision, rec.approver = "approved", res.approval.approver
    rec.approval_id, rec.content_sha = res.approval.id, res.approval.approved_sha or ""
    rec.tools_called = ["appeal.send"]
    rec.notes = "sent (simulated) after caregiver approval"
    rt.audit.append(rec)
    res.status = "sent"
    return res
