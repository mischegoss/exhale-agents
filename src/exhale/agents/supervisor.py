"""Supervisor: one messy request in, handed off across Offload, Admin and Support, with a trace.

The supervisor is an agent loop whose only tools are handoffs: the model decides which agent
gets which part, and the policy guard checks each handoff before it runs. It redacts and screens once at the
front door, routes each part to one agent, and passes each agent ONLY its own part. Every
downstream agent still runs its own guard skills, policy and gates, and every audit record
from the run carries the same trace id.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import DATA_DIR
from ..audit import AuditRecord
from ..policy import agent_policy, safety_policy
from ..runtime import SKILL_VERSIONS, Runtime
from ..loop import run_loop
from ..skills.pii_redact import restore
from ..skills.safety_screen import screen
from ..tools import Workspace
from ..trace import Tracer
from . import admin, offload
from ..workflows import support_triage


@dataclass
class HandoffResult:
    status: str                                   # done | blocked
    trace: Tracer
    routes: list[dict] = field(default_factory=list)
    outcomes: dict = field(default_factory=dict)  # agent -> short, redacted outcome
    caregiver_summary: str = ""
    resources: list[str] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)  # the supervisor's own tool calls (handoffs)
    agent_steps: list[dict] = field(default_factory=list)  # tool calls made by the agents it handed off to
    items: list[dict] = field(default_factory=list)   # what the caregiver's app shows, still tokenized
    vault: dict = field(default_factory=dict, repr=False)  # token -> raw value; memory only, never serialized
    note: str = ""                                    # the supervisor's closing line to the caregiver
    audit: dict | None = None


def _item_status(item, steps: list[dict]) -> tuple[str, str | None]:
    """('waiting', approval id) if the tool call that made this item is held at a gate for a person."""
    for st in steps:
        a = st["args"]
        made_it = (a.get("text") == item.text) or (item.kind == "grocery_item" and a.get("household") == item.household
                                                   and item.text in a.get("items", []))
        if made_it and st["decision"] != "denied":
            return {"pending": "waiting", "auto_standing": "pre-approved"}.get(st["decision"], "done"), st.get("approval_id")
    return "done", None


def run(request: str, rt: Runtime) -> HandoffResult:
    pol = agent_policy("supervisor")
    tr = Tracer(rt.known_values)
    rt.audit.trace_id = tr.trace_id
    rec = AuditRecord(agent=pol.name, action="request.route", agent_version=pol.version, prompt_sha=pol.prompt_sha,
                      skills=SKILL_VERSIONS, model=rt.model_label(pol.model), backend=rt.backend.name)
    res = HandoffResult(status="done", trace=tr)
    try:
        with tr.span("route request", "Supervisor", policy=f"supervisor v{pol.version}"):
            with tr.span("redact", "pii-redact") as sp:
                red = rt.redactor.redact(request)
                sp.attrs["result"] = f"{len(red.tokens)} tokens"
                sp.attrs["tokens"] = red.tokens
            rec.redaction_tokens = red.tokens
            res.vault = dict(red.vault)
            with tr.span("screen", "safety-screen") as sp:
                scr = screen(red.text)
                sp.attrs["result"] = ",".join(scr.flags) or "clear"
            rec.safety_flags = scr.flags
            rec.tools_called += ["skill:pii-redact", "skill:safety-screen"]
            if any(f in pol.raw["safety"]["block_on"] for f in scr.flags):
                res.status = "blocked"
                if "crisis" in scr.flags:
                    res.resources = safety_policy()["crisis_resources"]
                rt.queue.request("safety", "safety.review", f"Request flagged {scr.flags} before routing", agent="supervisor")
                with tr.span("stop: no agent runs", "Supervisor", gate="safety", approver="support_lead"):
                    pass
                rec.gate, rec.decision, rec.approver = "safety", "blocked", "support_lead"
                res.audit = rt.audit.append(rec)
                return res

            counter = {"n": 0}

            def handoff(agent: str, args) -> str:
                """Runs inside a handoff tool call: one downstream agent, its own guards and gates."""
                counter["n"] += 1
                i = counter["n"]
                res.routes.append({"agent": agent, "text": args.text, "reason": args.reason})
                with tr.span(f"part {i}", agent.capitalize(), reason=args.reason) as sp:
                    if agent == "offload":
                        o = offload.run(args.text, rt)
                        res.agent_steps += [{**x, "agent": "offload"} for x in o.steps]
                        if o.plan:
                            res.items += [{"agent": "offload", "kind": it.kind, "text": it.text, "when": it.when,
                                           "household": it.household, "status": st, "approval_id": aid}
                                          for it in o.plan.items for st, aid in [_item_status(it, o.steps)]]
                        pending = [a for a in o.approvals if a.status == "pending"]
                        n_items = len(o.plan.items) if o.plan else 0
                        sp.attrs["result"] = f"{n_items} items, {len(pending)} waiting"
                        if pending:
                            sp.attrs["gate"] = ",".join(sorted({a.gate for a in pending}))
                            sp.attrs["approver"] = "caregiver"
                        res.outcomes.setdefault("offload", []).append(restore(o.caregiver_view, red.vault) if o.plan else o.status)
                        return f"Offload {o.status}: {n_items} items, {len(pending)} waiting for the caregiver."
                    if agent == "admin":
                        pol.require_tool("documents.read_redacted")
                        if args.task == "visit_prep":
                            a = admin.prep_visit((DATA_DIR / "visit_notes.txt").read_text(), "Dr. Okafor", "December 14", rt)
                            sp.attrs["result"] = "visit prep drafted"
                        else:
                            a = admin.draft_appeal((DATA_DIR / "denial_letter.txt").read_text(), "MRI of the brain", rt)
                            sp.attrs["result"] = f"appeal {a.status}"
                            if a.approval:
                                sp.attrs["gate"] = a.approval.gate
                                sp.attrs["approver"] = a.approval.approver
                        res.outcomes.setdefault("admin", []).append(a.caregiver_view or a.status)
                        res.vault.update(a.vault)        # so the caregiver's screen can show the letter's real values
                        res.items.append({"agent": "admin", "kind": "document",
                                          "text": "Visit prep sheet for the appointment" if args.task == "visit_prep"
                                          else "Insurance appeal letter (draft)",
                                          "detail": a.caregiver_view, "status": "waiting" if a.approval else "done",
                                          "approval_id": a.approval.id if a.approval else None})
                        return f"Admin: {sp.attrs['result']}" + (", waiting for the caregiver." if a.approval else ".")
                    t = support_triage.triage({"id": f"{tr.trace_id}-{i}", "body": args.text}, rt)
                    sp.attrs["result"] = f"{t.category or '-'} -> {t.route}"
                    if t.route == "owner_review":
                        sp.attrs["gate"] = "account_changes" if t.owner == "support_lead" else "code_changes"
                        sp.attrs["approver"] = t.owner
                    res.outcomes.setdefault("support", []).append(
                        restore(t.reply or "", red.vault) + (f" [routed to {t.owner}]" if t.owner else ""))
                    res.items.append({"agent": "support", "kind": "answer", "text": t.reply or "A person from our team will reply.",
                                      "status": "with our team" if t.owner else "done"})
                    return f"Support: {t.category or '-'}, " + (f"routed to the {t.owner}." if t.owner else "answered.")

            with tr.span("plan and hand off", "Supervisor") as sp:
                loop = run_loop(rt, pol, f"REQUEST:\n{red.text}", Workspace(roles=rt.roles, handoff=handoff),
                                allowed_tokens=set(red.tokens), on_gate=lambda *a: None)
                sp.attrs["result"] = " | ".join(r["agent"] for r in res.routes) or "no handoffs"
                if loop.denied:
                    sp.attrs["refused"] = ", ".join(loop.denied)
            rec.tools_called.append(f"model:{rec.model}")
            rec.tools_called += list(dict.fromkeys(loop.executed))
            rec.denied_tools, rec.loop_turns = loop.denied, loop.turns
            res.steps = [x.as_dict() for x in loop.steps]
            res.note = restore(loop.final_text, red.vault)
        rec.decision = "auto"
        rec.notes = f"{len(res.routes)} handoffs in {loop.turns} turns: " + ", ".join(r["agent"] for r in res.routes)
        res.audit = rt.audit.append(rec)
        lines = []
        for agent, outs in res.outcomes.items():
            lines.append(f"{agent.capitalize()}:")
            lines += ["  " + o.replace("\n", "\n  ") for o in outs]
        res.caregiver_summary = "\n".join(lines)
        return res
    finally:
        rt.audit.trace_id = ""
