"""Insights agent: research synthesis a reviewer can verify.

A week of check-in answers -> redact -> themes with counts and source links -> a
verification pass (every quote must appear verbatim in the answer it cites) -> editor gate.
Nothing is published by the agent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..audit import AuditRecord
from ..gates import Approval
from ..policy import agent_policy
from ..runtime import SKILL_VERSIONS, Runtime
from ..schemas import ThemeReport
from ..skills.safety_screen import screen


@dataclass
class VerifiedTheme:
    title: str
    summary: str
    count: int
    source_ids: list[str]
    quotes: list[dict]
    verified: bool
    problems: list[str] = field(default_factory=list)


@dataclass
class InsightsResult:
    status: str
    themes: list[VerifiedTheme] = field(default_factory=list)
    rejected: list[VerifiedTheme] = field(default_factory=list)
    safety_followups: list[str] = field(default_factory=list)
    quarantined: list[str] = field(default_factory=list)   # answers that tried to instruct the agent
    approval: Approval | None = None
    audit: dict | None = None


def verify(report: ThemeReport, sources: dict[str, str], min_sources: int) -> tuple[list[VerifiedTheme], list[VerifiedTheme]]:
    ok, bad = [], []
    for t in report.themes:
        problems = []
        ids = list(dict.fromkeys(t.source_ids))
        missing = [i for i in ids if i not in sources]
        if missing:
            problems.append(f"cites unknown sources {missing}")
        if len(ids) < min_sources:
            problems.append(f"only {len(ids)} source(s); policy needs {min_sources}")
        for q in t.quotes:
            if q.source_id not in sources or q.text.strip().lower() not in sources[q.source_id].lower():
                problems.append(f"quote not found verbatim in {q.source_id}: '{q.text[:40]}'")
        vt = VerifiedTheme(t.title, t.summary, len(ids), ids, [q.model_dump() for q in t.quotes], not problems, problems)
        (ok if not problems else bad).append(vt)
    return ok, bad


def run(checkins: list[dict], rt: Runtime) -> InsightsResult:
    pol = agent_policy("insights")
    rec = AuditRecord(agent=pol.name, action="insights.synthesize", agent_version=pol.version,
                      prompt_sha=pol.prompt_sha, skills=SKILL_VERSIONS, model=rt.model_label(pol.model), backend=rt.backend.name)
    if not pol.enabled:
        rec.decision = "handed_off"
        return InsightsResult(status="handed_off", audit=rt.audit.append(rec))

    pol.require_tool("checkins.read_redacted")
    rec.tools_called += ["checkins.read_redacted", "skill:pii-redact", "skill:safety-screen"]
    sources: dict[str, str] = {}
    followups: list[str] = []
    quarantined: list[str] = []
    tokens: set[str] = set()
    for c in checkins:
        red = rt.redactor.redact(c["answer"])
        row = pol.minimize({"checkin_id": c["id"], "redacted_answer": red.text})
        tokens |= set(red.tokens)
        flags = screen(row["redacted_answer"]).flags
        if "prompt_injection" in flags:
            quarantined.append(row["checkin_id"])  # data that tries to instruct the agent never reaches it
            continue
        if flags:
            followups.append(row["checkin_id"])   # a person follows up; the answer still counts for themes
        sources[row["checkin_id"]] = row["redacted_answer"]
    rec.redaction_tokens = sorted(tokens)

    user = "Check-in answers this week:\n" + "\n".join(f"[{k}] {v}" for k, v in sources.items())
    report = rt.gateway.complete(pol.name, pol.prompt_text, user, ThemeReport, model=pol.model)
    rec.tools_called.append(f"model:{rec.model}")

    ok, bad = verify(report, sources, pol.raw["verification"]["min_sources_per_theme"])
    pol.require_tool("themes.draft")
    rec.tools_called.append("themes.draft")
    gate = pol.needs_approval("themes.draft")
    approval = rt.queue.request(gate, "themes.draft", f"{len(ok)} verified themes from {len(sources)} answers", agent=pol.name)
    rec.gate, rec.decision, rec.approver = gate, "pending", approval.approver
    rec.notes = (f"{len(ok)} themes verified, {len(bad)} rejected by citation check, "
                 f"{len(followups)} safety follow-ups, {len(quarantined)} quarantined as injection")
    rec.minutes_saved_est = 90.0           # a researcher's manual affinity-mapping pass, estimated
    rec.review_minutes_est = 10.0
    return InsightsResult(status="awaiting_editor", themes=ok, rejected=bad, safety_followups=followups,
                          quarantined=quarantined, approval=approval, audit=rt.audit.append(rec))
