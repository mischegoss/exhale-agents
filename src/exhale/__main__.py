"""Demo CLI.

    python -m exhale offload      # the 60-second voice note, end to end
    python -m exhale insights     # a week of check-ins -> verified themes -> editor gate
    python -m exhale admin        # visit prep sheet + insurance appeal behind the caregiver gate
    python -m exhale triage       # ten support tickets through the triage workflow
    python -m exhale audit        # print and verify the audit log
"""

from __future__ import annotations

import json
import sys

from . import DATA_DIR
from .runtime import Runtime


def _hr(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(0, 60 - len(title)))


def offload(rt: Runtime) -> None:
    from .agents import offload as agent
    note = (DATA_DIR / "voice_note_demo.txt").read_text()
    res = agent.run(note, rt)
    _hr("1. What the caregiver said (raw, stays on their device)")
    print(note.strip())
    _hr("2. What the model saw (after pii-redact)")
    print(res.redacted_input.strip())
    _hr("3. What the caregiver sees")
    print(res.caregiver_view)
    _hr("4. Gates")
    for a in res.approvals:
        extra = f" via standing approval {a.standing_approval}" if a.standing_approval else ""
        print(f"- {a.gate:<22} {a.status:<14} approver={a.approver}{extra}: {a.summary[:70]}")
    _hr("5. Time back")
    print(f"~{res.minutes_saved:.0f} min saved, ~{res.review_minutes:.0f} min reviewing, "
          f"net {res.minutes_saved - res.review_minutes:.0f} min")
    _hr("6. Audit record")
    print(json.dumps(res.audit, indent=2))


def insights(rt: Runtime) -> None:
    from .agents import insights as agent
    rows = [json.loads(l) for l in (DATA_DIR / "checkins_week.jsonl").read_text().splitlines() if l.strip()]
    res = agent.run(rows, rt)
    _hr(f"Themes from {len(rows)} check-ins ({res.status})")
    for t in res.themes:
        print(f"\n{t.title}  (n={t.count}; sources {', '.join(t.source_ids)})\n  {t.summary}")
        for q in t.quotes:
            print(f'  > "{q["text"]}" [{q["source_id"]}]')
    print(f"\nRejected by citation check: {len(res.rejected)}. Waiting on: {res.approval.approver}.")


def triage(rt: Runtime) -> None:
    from .workflows import support_triage
    rows = [json.loads(l) for l in (DATA_DIR / "support_tickets.jsonl").read_text().splitlines() if l.strip()]
    _hr("Support triage")
    for o in support_triage.run(rows, rt):
        flags = ",".join(o.safety_flags) or "-"
        print(f"{o.ticket_id}  {o.route:<13} owner={o.owner or '-':<13} category={o.category or '-':<16} flags={flags}")
        if o.resources:
            print("          resources shown: " + " ".join(o.resources))


def admin(rt: Runtime) -> None:
    from .agents import admin as agent
    prep = agent.prep_visit((DATA_DIR / "visit_notes.txt").read_text(), "Dr. Okafor", "December 14", rt)
    _hr("1. Doctor-visit prep sheet (stays inside Exhale, no gate)")
    print(prep.caregiver_view)
    res = agent.draft_appeal((DATA_DIR / "denial_letter.txt").read_text(), "MRI of the brain", rt)
    _hr("2. Insurance appeal draft (caregiver view)")
    print(res.caregiver_view)
    print("\nThe caregiver still needs to fill in:")
    for m in res.draft.missing_facts:
        print(f"- {m}")
    _hr("3. Trying to send it")
    try:
        agent.send_appeal(res, res.draft.body, rt)
    except agent.SendBlocked as e:
        print(f"Blocked: {e}")
    print(f"Caregiver approves ({res.approval.gate} gate)...")
    rt.queue.decide(res.approval.id, "caregiver", True)
    try:
        agent.send_appeal(res, res.draft.body, rt)
    except agent.SendBlocked as e:
        print(f"Blocked: {e}")
    filled = res.draft.body.replace("{{FILL:", "(caregiver filled:").replace("}}", ")")
    print(f"After filling the blanks: {agent.send_appeal(res, filled, rt).status}")
    _hr("4. Audit trail")
    for r in rt.audit.records()[-5:]:
        print(f"{r['action']:<18} decision={r['decision']:<9} gate={r['gate'] or '-':<20} {r['notes'][:60]}")


def audit(rt: Runtime) -> None:
    for r in rt.audit.records():
        print(f"{r['ts']}  {r['agent']:<15} {r['action']:<20} decision={r['decision']:<10} gate={r['gate'] or '-'}")
    ok, why = rt.audit.verify()
    print(f"\nHash chain: {'intact' if ok else 'BROKEN'} ({why}), {len(rt.audit.records())} records")


def main(argv: list[str]) -> int:
    cmds = {"offload": offload, "admin": admin, "insights": insights, "triage": triage, "audit": audit}
    if not argv or argv[0] not in cmds:
        print(__doc__)
        return 2
    rt = Runtime()
    print(f"[backend: {rt.backend.name}]")
    cmds[argv[0]](rt)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
