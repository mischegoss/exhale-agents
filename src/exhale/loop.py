"""The agent loop: the model decides which tools to call, and a policy guard checks every call.

    model turn -> tool calls -> guard (each call) -> run or refuse -> tool results -> model turn ...

The guard is the point of this module. Before a tool runs, it checks, in order:
  1. the tool exists in the catalog
  2. the agent's policy allows it (default deny, even if the model was never offered it)
  3. the arguments match the tool's schema
  4. the arguments hold no raw PII (tokens only)
  5. every token in the arguments was in the caregiver's request (no invented people)
  6. no text argument carries crisis language or medical advice (safety-screen on the way out)
  7. the run's tool-call budget is not used up
  8. the policy's gate: a gated tool still runs, but only as a draft that waits for a named person

A refused call is not an exception. The model gets an error result that names the rule, and can
recover (for example, draft the message it tried to send). Too many refusals, or too many turns,
end the run and hand it to a person. Every decision is recorded, so the UI and the audit log can
show exactly what the model asked for and what the policy let it do.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import ValidationError

from .gates import Approval
from .policy import AgentPolicy
from .skills.pii_redact import TOKEN_RE, contains_pii
from .skills.safety_screen import clinical_advice, screen
from .tools import CATALOG, Workspace


class UnredactedPrompt(ValueError):
    """Raised by the model gateway when a prompt or conversation still holds raw PII."""


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class Turn:
    """One model response. `content` is passed back to the model verbatim on the next turn."""
    content: list[Any]
    calls: list[ToolCall]
    text: str
    stop_reason: str


@dataclass
class Step:
    turn: int
    tool: str
    args: dict
    decision: str          # ok | pending | auto_standing | denied
    detail: str
    approval_id: str | None = None

    def as_dict(self) -> dict:
        return {"turn": self.turn, "tool": self.tool, "args": self.args, "decision": self.decision,
                "detail": self.detail, "approval_id": self.approval_id}


@dataclass
class LoopResult:
    status: str                         # done | handed_off
    final_text: str = ""
    turns: int = 0
    steps: list[Step] = field(default_factory=list)
    approvals: list[Approval] = field(default_factory=list)
    reason: str = ""

    @property
    def executed(self) -> list[str]:
        return [s.tool for s in self.steps if s.decision != "denied"]

    @property
    def denied(self) -> list[str]:
        return [s.tool for s in self.steps if s.decision == "denied"]


GateFn = Callable[[str, str, Any], Approval]   # (gate, tool name, validated args) -> Approval


@dataclass
class PolicyGuard:
    pol: AgentPolicy
    known_values: list[str]
    allowed_tokens: set[str]

    def check(self, call: ToolCall):
        """Return (validated args, None) or (None, reason it was refused)."""
        tool = CATALOG.get(call.name)
        if tool is None:
            return None, f"unknown tool '{call.name}'"
        if call.name not in self.pol.tools:
            return None, f"'{call.name}' is not in the {self.pol.name} agent's allowlist (policy {self.pol.name} v{self.pol.version})"
        try:
            args = tool.input_model.model_validate(call.input)
        except ValidationError as e:
            return None, "arguments do not match the tool schema: " + "; ".join(x["msg"] for x in e.errors()[:3])
        flat = json.dumps(args.model_dump(), ensure_ascii=False)
        if contains_pii(flat, self.known_values):
            return None, "arguments contain raw personal data; use the role tokens you were given"
        invented = set(TOKEN_RE.findall(flat)) - self.allowed_tokens
        if invented:
            return None, f"tokens {sorted(invented)} were not in the request; do not invent people or places"
        if tool.effect == "route":
            return args, None    # routing passes the caregiver's own words on; the next agent screens them
        text = " ".join(v for v in _strings(args.model_dump()))
        flags = set(screen(text).flags) & {"crisis", "medical_advice_request"}
        if clinical_advice(text):
            flags.add("clinical advice")
        if flags:
            return None, f"safety-screen flagged the content ({', '.join(sorted(flags))}); Exhale does not give medical advice"
        return args, None


def _strings(x) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return [s for v in x.values() for s in _strings(v)]
    if isinstance(x, list):
        return [s for v in x for s in _strings(v)]
    return []


def run_loop(rt, pol: AgentPolicy, user: str, ws: Workspace, allowed_tokens: set[str], on_gate: GateFn) -> LoopResult:
    limits = pol.raw.get("loop", {})
    max_turns, max_denials = limits.get("max_turns", 6), limits.get("max_denials", 3)
    max_calls = limits.get("max_tool_calls", 40)
    tools = [CATALOG[name].spec() for name in pol.tools if name in CATALOG]   # offer only what policy allows
    guard = PolicyGuard(pol, rt.known_values, allowed_tokens)
    messages: list[dict] = [{"role": "user", "content": user}]
    res = LoopResult(status="done")

    for turn_no in range(1, max_turns + 1):
        try:
            turn = rt.gateway.step(pol.name, pol.prompt_text, messages, tools, model=pol.model)
        except UnredactedPrompt:
            if turn_no == 1:
                raise
            # The model itself wrote a raw value into a tool call. The guard already refused the
            # call; the conversation now holds that value, so it is never sent back to a model.
            res.status, res.reason = "handed_off", "the model wrote personal data into a tool call; stopped and handed to a person"
            return res
        res.turns = turn_no
        messages.append({"role": "assistant", "content": turn.content})
        if not turn.calls:
            res.final_text = turn.text
            return res
        results = []
        for call in turn.calls:
            args, refusal = guard.check(call)
            if not refusal and len(res.executed) >= max_calls:
                refusal = f"tool-call budget of {max_calls} for this run is used up"
            if refusal:
                res.steps.append(Step(turn_no, call.name, call.input, "denied", refusal))
                results.append({"type": "tool_result", "tool_use_id": call.id, "is_error": True,
                                "content": f"Refused by policy: {refusal}"})
                continue
            out = CATALOG[call.name].handler(args, ws)
            gate = pol.needs_approval(call.name)
            step = Step(turn_no, call.name, args.model_dump(exclude_none=True), "ok", out)
            if gate:
                appr = on_gate(gate, call.name, args)
                res.approvals.append(appr)
                step.approval_id = appr.id
                if appr.status == "auto_standing":
                    step.decision, out = "auto_standing", out + f" Covered by standing approval {appr.standing_approval}."
                else:
                    step.decision, out = "pending", out + f" Waiting for the {appr.approver} to approve ({appr.id})."
                step.detail = out
            res.steps.append(step)
            results.append({"type": "tool_result", "tool_use_id": call.id, "content": out})
        messages.append({"role": "user", "content": results})
        if len(res.denied) >= max_denials:
            res.status, res.reason = "handed_off", f"{len(res.denied)} tool calls refused; stopped and handed to a person"
            return res
    res.status, res.reason = "handed_off", f"no answer within {max_turns} turns; stopped and handed to a person"
    return res
