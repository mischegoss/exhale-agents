"""Weekly insights workflow: a week of customer check-ins becomes a cited brief for the team.

check-ins -> pii-redact + safety-screen (skills, per answer) -> injection quarantined, distress
flagged for follow-up -> Insights agent finds themes -> citation check (every quote verbatim in
its source) -> editor gate -> brief.

A researcher would spend an afternoon affinity-mapping these by hand. The editor now spends
minutes checking a brief in which every claim links to its source.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..agents import insights
from ..gates import Approval
from ..runtime import Runtime


@dataclass
class WeeklyBrief:
    answers: int
    themes: list[dict] = field(default_factory=list)       # verified, with counts, sources and quotes
    rejected: list[dict] = field(default_factory=list)     # failed the citation check: never shown as findings
    followups: list[str] = field(default_factory=list)     # answers a person should follow up on
    quarantined: list[str] = field(default_factory=list)   # answers that tried to instruct the agent
    approval: Approval | None = None
    brief: str = ""
    minutes_saved: float = 0.0
    review_minutes: float = 0.0


def run(checkins: list[dict], rt: Runtime) -> WeeklyBrief:
    res = insights.run(checkins, rt)
    themes = [{"title": t.title, "summary": t.summary, "count": t.count, "sources": t.source_ids,
               "quotes": t.quotes} for t in res.themes]
    lines = [f"# This week from {len(checkins)} caregiver check-ins", ""]
    for t in themes:
        lines.append(f"- **{t['title']}** ({t['count']} caregivers): {t['summary']}")
        lines += [f"  > \"{q['text']}\" ({q['source_id']})" for q in t["quotes"][:1]]
    if res.safety_followups:
        lines += ["", f"{len(res.safety_followups)} answers flagged for a person to follow up: {', '.join(res.safety_followups)}."]
    audit = res.audit or {}
    return WeeklyBrief(answers=len(checkins), themes=themes,
                       rejected=[{"title": t.title, "problems": t.problems} for t in res.rejected],
                       followups=res.safety_followups, quarantined=res.quarantined, approval=res.approval,
                       brief="\n".join(lines), minutes_saved=audit.get("minutes_saved_est", 0.0),
                       review_minutes=audit.get("review_minutes_est", 0.0))
