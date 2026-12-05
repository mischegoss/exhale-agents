"""Supervisor: one messy request in, handed off across Offload, Admin and Support, with a trace.

The supervisor holds no tools of its own except handoffs. It redacts and screens once at the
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
from ..schemas import RoutingPlan
from ..skills.pii_redact import restore
from ..skills.safety_screen import screen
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
    audit: dict | None = None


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
            with tr.span("screen", "safety-screen") as sp:
                scr = screen(red.text)
                sp.attrs["result"] = ",".join(scr.flags) or "clear"
            rec.safety_flags = scr.flags
            rec.tools_called += ["skill:pii-redact", "skill:safety-screen"]
            if any(f in pol.raw["safety"]["block_on"] for f in scr.flags):
                res.status = "blocked"
                if "crisis" in scr.flags:
                    res.resources = safety_policy()["crisis_resources"]
                rt.queue.request("safety", "safety.review", f"Request flagged {scr.flags} before routing")
                with tr.span("stop: no agent runs", "Supervisor", gate="safety", approver="support_lead"):
                    pass
                rec.gate, rec.decision, rec.approver = "safety", "blocked", "support_lead"
                res.audit = rt.audit.append(rec)
                return res

            with tr.span("plan routes", "Supervisor") as sp:
                plan = rt.gateway.complete(pol.name, pol.prompt_text, f"REQUEST:\n{red.text}", RoutingPlan, model=pol.model)
                plan.routes = plan.routes[: pol.raw["handoff"]["max_routes"]]
                sp.attrs["result"] = " | ".join(r.agent for r in plan.routes)
            rec.tools_called.append(f"model:{rec.model}")

            for i, r in enumerate(plan.routes, 1):
                tool = f"handoff.{r.agent}"
                pol.require_tool(tool)                       # default deny on handoff targets
                rec.tools_called.append(tool)
                res.routes.append({"agent": r.agent, "text": r.text, "reason": r.reason})
                actor = r.agent.capitalize()
                with tr.span(f"part {i}", actor, reason=r.reason) as sp:
                    if r.agent == "offload":
                        o = offload.run(r.text, rt)
                        pending = [a for a in o.approvals if a.status == "pending"]
                        sp.attrs["result"] = f"{len(o.plan.items) if o.plan else 0} items, {len(pending)} waiting"
                        if pending:
                            sp.attrs["gate"] = ",".join(sorted({a.gate for a in pending}))
                            sp.attrs["approver"] = "caregiver"
                        res.outcomes.setdefault("offload", []).append(restore(o.caregiver_view, red.vault) if o.plan else o.status)
                    elif r.agent == "admin":
                        pol.require_tool("documents.read_redacted")
                        if r.admin_task == "visit_prep":
                            a = admin.prep_visit((DATA_DIR / "visit_notes.txt").read_text(), "Dr. Okafor", "December 14", rt)
                            sp.attrs["result"] = "visit prep drafted"
                        else:
                            a = admin.draft_appeal((DATA_DIR / "denial_letter.txt").read_text(), "MRI of the brain", rt)
                            sp.attrs["result"] = f"appeal {a.status}"
                            if a.approval:
                                sp.attrs["gate"] = a.approval.gate
                                sp.attrs["approver"] = a.approval.approver
                        res.outcomes.setdefault("admin", []).append(a.caregiver_view or a.status)
                    else:
                        t = support_triage.triage({"id": f"{tr.trace_id}-{i}", "body": r.text}, rt)
                        sp.attrs["result"] = f"{t.category or '-'} -> {t.route}"
                        if t.route == "owner_review":
                            sp.attrs["gate"] = "account_changes" if t.owner == "support_lead" else "code_changes"
                            sp.attrs["approver"] = t.owner
                        res.outcomes.setdefault("support", []).append(
                            restore(t.reply or "", red.vault) + (f" [routed to {t.owner}]" if t.owner else ""))
        rec.decision = "auto"
        rec.notes = f"{len(plan.routes)} handoffs: " + ", ".join(r.agent for r in plan.routes)
        res.audit = rt.audit.append(rec)
        lines = []
        for agent, outs in res.outcomes.items():
            lines.append(f"{agent.capitalize()}:")
            lines += ["  " + o.replace("\n", "\n  ") for o in outs]
        res.caregiver_summary = "\n".join(lines)
        return res
    finally:
        rt.audit.trace_id = ""
