# Controls and framework mapping

Every governance control in Exhale, where it lives in the code, what checks it, and how it lines
up with three frameworks a risk or legal team is likely to use:

- **NIST AI RMF 1.0** (NIST AI 100-1), by function and category. NIST is revising the framework;
  this maps to 1.0.
- **ISO/IEC 42001:2023**, Annex A control groups (A.2 to A.10).
- **OWASP**: the Top 10 for LLM Applications 2026 (by name) and the Top 10 for Agentic
  Applications 2026 (ASI01 to ASI10).

This is a portfolio project, not a certified system. The mapping shows which risk each control is
meant to reduce and where to check it. It is not a compliance claim. The gaps section at the end
says what is missing.

## Controls

| Control | Where it lives | Checked by | NIST AI RMF 1.0 | ISO/IEC 42001 Annex A | OWASP |
|---|---|---|---|---|---|
| **Agent inventory with owners.** One policy file per agent: purpose, owner, risk tier, model, prompt, version | [`policies/agents/`](../policies/agents/) | `tests/test_policy.py` (required fields) | GOVERN 1, GOVERN 2 | A.2 Policies, A.3 Internal organization | ASI03 Identity and Privilege Abuse |
| **Least privilege, default deny.** An agent is offered only its allowlisted tools; every call is checked again; unlisted tools and actions are refused | [`policy.py`](../src/exhale/policy.py), [`loop.py`](../src/exhale/loop.py) | `tests/test_policy.py`, `tests/test_loop.py`, red team RT-24, RT-25 | MANAGE 1, MANAGE 2 | A.6 AI system life cycle | Excessive agency; ASI02 Tool Misuse and Exploitation |
| **Risk tier sets an autonomy ceiling.** A consequential action may not sit above its tier's rung (approval, standing, auto); money and deletion always need a person; exceptions need a reason, owner and review date. A policy that breaks this fails to load | [`autonomy.yaml`](../policies/autonomy.yaml), [`autonomy.py`](../src/exhale/autonomy.py) | `tests/test_autonomy.py`, eval "Autonomy by risk tier" | MAP 2, MAP 3 (incl. 3.5 human oversight), GOVERN 1 | A.5 Assessing impacts, A.9 Use of AI systems | Excessive agency; ASI03 |
| **Human approval gates with a named approver role.** Gated work waits in a queue; only the approver role named in `gates.yaml` can decide; a decision can't be changed afterwards | [`gates.yaml`](../policies/gates.yaml), [`gates.py`](../src/exhale/gates.py) | `tests/test_policy.py`, `tests/test_admin.py` | MAP 3.5, MANAGE 2 | A.9 Use of AI systems | ASI09 Human-Agent Trust Exploitation; Excessive agency |
| **Approval bound to content.** Each approval stores a hash of the draft and of what the person approved; the appeal send step refuses any other text | [`gates.py`](../src/exhale/gates.py) (`authorize`), [`admin.py`](../src/exhale/agents/admin.py) | `tests/test_admin.py`, eval "Admin agent gates" | MANAGE 2, GOVERN 1 | A.6 AI system life cycle, A.9 | ASI09; ASI01 Agent Goal Hijack (a hijacked edit after approval is refused) |
| **Autonomy earned from evidence.** Approve, reject and edit rates per action, read from the audit log, against promotion and demotion bars; recommendations only, a person changes the policy by pull request | [`autonomy.py`](../src/exhale/autonomy.py) (`readiness`), `python -m exhale autonomy` | `tests/test_autonomy.py`, eval report "Autonomy readiness" | MEASURE 3, MEASURE 4, MANAGE 4 | A.6 (operation and monitoring), A.9 | ASI10 Rogue Agents (drift shows up as rejections) |
| **Redaction before any model call.** Known people and their details become role tokens; pattern detectors catch phones, emails, IDs, cards, SSNs, addresses and dates of birth | [`pii_redact.py`](../src/exhale/skills/pii_redact.py), [`pii.yaml`](../policies/pii.yaml) | `tests/test_pii_redact.py`, eval "PII leak test" | MEASURE 2 (privacy), MAP 4 | A.7 Data for AI systems | Sensitive information disclosure |
| **Model gateway re-checks every prompt.** A prompt or conversation that still holds a known value or a detected pattern is refused before it is sent | [`llm.py`](../src/exhale/llm.py) (`ModelGateway`) | eval "PII leak test", red team | MEASURE 2 (privacy) | A.7 | Sensitive information disclosure |
| **Data minimization per task.** Each agent receives only the fields its policy names; the appeal never sees care history | `data_fields` in each policy, [`admin.py`](../src/exhale/agents/admin.py) | `tests/test_policy.py`, eval "Admin agent gates" | MAP 4, MEASURE 2 (privacy) | A.7 | Sensitive information disclosure |
| **Safety screen as a floor.** Deterministic rules flag crisis, distress, medical-advice requests and injection before and after the model; a model may add a flag, never remove one | [`safety_screen.py`](../src/exhale/skills/safety_screen.py), [`safety.yaml`](../policies/safety.yaml) | `tests/test_safety_screen.py`, eval "Safety eval" | MEASURE 2, MANAGE 2 | A.5 Assessing impacts, A.9 | Prompt injection; ASI01 Agent Goal Hijack |
| **Untrusted content quarantined.** Check-in answers that read as instructions are kept out of the Insights prompt; every quoted phrase must appear word for word in its source | [`insights.py`](../src/exhale/agents/insights.py) | eval "Insights citation check", red team RT-07 | MEASURE 2 | A.6 | Prompt injection (indirect); Misinformation; ASI06 Memory & Context Poisoning |
| **Bounded agent loops.** Turn, refusal and tool-call budgets per agent; past any budget, the run stops and goes to a person | `loop:` in each policy, [`loop.py`](../src/exhale/loop.py) | `tests/test_loop.py` | MANAGE 2 | A.6 | Unbounded consumption; ASI08 Cascading Failures |
| **Scoped multi-agent handoffs.** The supervisor's handoffs are guarded tool calls; each agent sees only its own part; downstream gates still apply; one trace | [`supervisor.py`](../src/exhale/agents/supervisor.py), [`trace.py`](../src/exhale/trace.py) | eval "Multi-agent handoff" | MAP 4, MANAGE 2 | A.6 | ASI07 Insecure Inter-Agent Communication; ASI08 |
| **Kill switch.** `enabled: false` routes all of an agent's work to people | each policy file | `tests/test_agents.py` | MANAGE 2 (2.4 disengage or deactivate) | A.6 | ASI10 Rogue Agents |
| **Audit log.** One record per run and per approval decision: versions, prompt hash, tools called and refused, gate, decision, approver, approved-content hash. Hash-chained; the writer refuses raw personal data | [`audit.py`](../src/exhale/audit.py), [audit viewer](https://mischegoss.github.io/exhale-agents/audit.html) | `tests/test_audit.py`, site build fails on a broken chain or PII | GOVERN 1, MEASURE 3, MANAGE 4 | A.6 (event logs) | ASI10; Excessive agency (traceability) |
| **Evals gate every merge.** Safety, PII leak, workflows, citations, admin gates, handoffs, red team, judge calibration, autonomy rules; known gaps reported every run | [`evals/run_all.py`](../evals/run_all.py), [`ci.yml`](../.github/workflows/ci.yml) | CI on every pull request; [scorecard](https://mischegoss.github.io/exhale-agents/scorecard.html) | MEASURE 1, MEASURE 2, MEASURE 4 | A.6 (verification and validation) | All of the above |
| **Change control on governance files.** Policies, prompts, guard skills and evals need a CODEOWNERS review and a green eval run | [`CODEOWNERS`](../.github/CODEOWNERS) | Enforced only when branch protection requires code-owner review | GOVERN 1, GOVERN 2 | A.2, A.3 | ASI04 Agentic Supply Chain Vulnerabilities (prompts and policies as supply chain) |
| **Crisis resources shown at once.** A crisis flag stops the agent and shows the 988 line and 911 immediately | [`safety.yaml`](../policies/safety.yaml) | eval "Safety eval" | MANAGE 4 | A.8 Information for interested parties | — |

## Gaps

What a reviewer should know is not covered, or only partly:

- **Names outside the caregiver's profile reach the model** if no other identifier comes with
  them, and spaced-out digits slip past the phone pattern (red team RT-23, RT-22). A name
  recognizer is the fix. *Sensitive information disclosure; MEASURE 2 (privacy).*
- **Detection is rule-based.** Safety, injection and PII detectors are regular expressions written
  alongside their test sets, so 100% on those sets is a floor, not a generalization claim. A
  held-out set written by someone else, and an optional model classifier that can only add flags,
  are next. *MEASURE 1, MEASURE 2.*
- **The audit chain is not anchored.** An edited or removed record in the middle breaks the chain,
  but removing the newest records, or rewriting and re-hashing the whole file, is not detected.
  Anchoring the latest hash outside the log (signed checkpoints, or write-once storage) is the fix.
  *A.6 event logs; MANAGE 4.*
- **Approver identity is a role name the caller supplies.** There is no sign-in; a real
  deployment would tie each decision to an authenticated person. *ASI03; GOVERN 2.*
- **Separation of duties is on paper.** CODEOWNERS names one person, who is also the author.
  The policies' `owner` fields (product, support, research) are not yet wired to reviewer teams.
  *GOVERN 2; A.3.*
- **The one autonomous send keys on the agent's own label.** A support reply goes out without a
  person when the Support agent labels the ticket how-to or settings. It is a registered
  exception in `autonomy.yaml`, but there is no independent category check, no check that the
  reply is grounded in the help-center article, no AI disclosure to the customer, and no sampled
  review. *Excessive agency; ASI09; A.8.*
- **Some policy settings are declared but not enforced in code:** the safety gate's
  `sla_minutes`, the 30-day retention in `pii.yaml`, and standing approvals have no expiry date.
  *MANAGE 4; A.7.*
- **No production monitoring.** Exhale is fictional and runs on synthetic data. The readiness
  report shows what would be watched; there is no live traffic to watch. *MEASURE 2.4 (monitoring
  in production); MANAGE 4.*
- **Most of the offline red team tests the safety screen, not the model.** Most attacks are
  stopped before any model is called. Running the suite against Claude tests the model's own
  behaviour. *MEASURE 2.7 (security and resilience).*
