"""Risk tiers as controls, and the evidence an action needs to earn more autonomy.

Two jobs, both driven by policies/autonomy.yaml:

1. `validate(policy)` runs whenever an agent policy is loaded. A consequential action (one that
   leaves Exhale, moves money, deletes or publishes, or is gated at all) may not sit higher on the
   ladder approval -> standing -> auto than the agent's risk tier allows, unless it is listed as
   an exception with a reason, an owner and a review date. A policy that breaks its tier raises
   PolicyViolation, so it can't run and it fails CI.

2. `readiness(records)` reads approval decisions from the audit log and reports, per action, how
   often a person rejected or edited the agent's draft, and whether the action meets the bar to
   move up (or down) one rung. It only recommends. A person changes the policy, through a pull
   request that CODEOWNERS and CI review.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

from . import POLICY_DIR

IRREVERSIBLE = ("send", "order", "place", "pay", "publish", "refund", "delet", "merge")


@lru_cache(maxsize=None)
def rules(policy_dir: str = str(POLICY_DIR)) -> dict:
    return yaml.safe_load((Path(policy_dir) / "autonomy.yaml").read_text())


def level(action: dict) -> str:
    """Where an action sits on the ladder."""
    if action.get("autonomy") == "auto":
        return "auto"
    return "standing" if action.get("standing_approval_eligible") else "approval"


def consequential(name: str, action: dict) -> bool:
    from .tools import CATALOG   # local import: tools does not depend on policies
    tool = CATALOG.get(name)
    return (any(w in name for w in IRREVERSIBLE) or bool(action.get("gate"))
            or (tool is not None and tool.effect == "external"))


def ceiling_for(name: str, tier: str) -> str:
    r = rules()
    if any(w in name for w in r.get("always_approval", [])):
        return "approval"
    return r["tiers"][tier]["ceiling"]


def exception_for(agent: str, action: str) -> dict | None:
    return next((e for e in rules().get("exceptions", []) if e["agent"] == agent and e["action"] == action), None)


def validate(raw: dict) -> None:
    """Raise PolicyViolation if a policy grants more autonomy than its risk tier allows."""
    from .policy import PolicyViolation
    r = rules()
    agent, tier = raw.get("agent", "?"), raw.get("risk_tier")
    if tier not in r["tiers"]:
        raise PolicyViolation(f"{agent}: risk_tier '{tier}' is not one of {sorted(r['tiers'])}")
    ladder = r["ladder"]
    for name, a in (raw.get("actions") or {}).items():
        if not consequential(name, a):
            continue
        lv, ceiling = level(a), ceiling_for(name, tier)
        if ladder.index(lv) <= ladder.index(ceiling):
            continue
        exc = exception_for(agent, name)
        if exc and exc.get("level") == lv:
            continue
        raise PolicyViolation(f"{agent}: '{name}' is set to {lv}, above its ceiling ({ceiling}, {tier} tier), "
                              f"and has no exception in autonomy.yaml")


def _rate(part: int, whole: int) -> float:
    return round(part / whole, 3) if whole else 0.0


def readiness(records: list[dict], today: date | None = None) -> list[dict]:
    """One row per consequential action in every agent policy, with its decision history."""
    from .policy import all_agent_policies
    r, today = rules(), today or date.today()
    ladder = r["ladder"]
    stats: dict[tuple[str, str], dict] = defaultdict(lambda: {"approved": 0, "rejected": 0, "edited": 0})
    for rec in records:
        if rec.get("action") != "approval.decide" or rec.get("decision") not in ("approved", "rejected"):
            continue
        s = stats[(rec.get("for_agent", ""), rec.get("for_action", ""))]
        s[rec["decision"]] += 1
        s["edited"] += 1 if rec.get("decision") == "approved" and rec.get("edited") else 0

    rows = []
    for pol in all_agent_policies():
        tier = pol.raw["risk_tier"]
        for name, a in pol.raw.get("actions", {}).items():
            if not consequential(name, a):
                continue
            ceiling = ceiling_for(name, tier)
            s = stats[(pol.name, name)]
            n = s["approved"] + s["rejected"]
            lv = level(a)
            row = {"agent": pol.name, "action": name, "tier": tier, "level": lv, "ceiling": ceiling,
                   "decisions": n, "reject_rate": _rate(s["rejected"], n), "edit_rate": _rate(s["edited"], n)}
            row["recommendation"] = _recommend(pol.name, name, row, ladder, r, today)
            rows.append(row)
    return rows


def _recommend(agent: str, action: str, row: dict, ladder: list[str], r: dict, today: date) -> str:
    exc = exception_for(agent, action)
    if exc:
        due = date.fromisoformat(str(exc["review_by"]))
        return (f"exception (owner: {exc['owner']}), review overdue since {due}" if due < today
                else f"exception (owner: {exc['owner']}), review by {due}")
    n, dem = row["decisions"], r["demotion"]
    if n >= dem["min_decisions"] and row["reject_rate"] > dem["max_reject_rate"]:
        return ("demotion candidate: rejected too often" if row["level"] != "approval"
                else "hold at approval: rejected too often, review the drafts")
    i = ladder.index(row["level"])
    if i + 1 >= len(ladder):
        return "top of the ladder"
    nxt = ladder[i + 1]
    if ladder.index(nxt) > ladder.index(row["ceiling"]):
        why = "money or deletion" if row["ceiling"] == "approval" and r["tiers"][row["tier"]]["ceiling"] != "approval" else f"{row['tier']} tier"
        return f"at its ceiling ({row['ceiling']}, {why})"
    bar = r["promotion"][f"{row['level']}_to_{nxt}"]
    if n < bar["min_decisions"]:
        return f"needs {bar['min_decisions'] - n} more decisions before {nxt} can be considered"
    if row["reject_rate"] <= bar["max_reject_rate"] and row["edit_rate"] <= bar["max_edit_rate"]:
        return f"promotion candidate for {nxt}: a person decides, by pull request"
    return f"hold: reject or edit rate above the bar for {nxt}"


def report_markdown(rows: list[dict]) -> list[str]:
    out = ["| Agent | Action | Tier | Level | Decisions | Rejected | Edited | Recommendation |",
           "|---|---|---|---|---|---|---|---|"]
    out += [f"| {x['agent']} | `{x['action']}` | {x['tier']} | {x['level']} | {x['decisions']} | "
            f"{x['reject_rate']:.0%} | {x['edit_rate']:.0%} | {x['recommendation']} |" for x in rows]
    return out
