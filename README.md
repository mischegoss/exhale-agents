# Monday at Exhale

[![CI](https://github.com/mischegoss/exhale-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/mischegoss/exhale-agents/actions/workflows/ci.yml)

**A three-person company run by governed agents. Agents do the routine work, and people approve what matters.**

**[▶ Try the live demo](https://mischegoss.github.io/exhale-agents/?tour)** (it runs in your browser, with no sign-up and no key)

[![The Monday demo: three lanes, a policy refusal, a named approver](docs/demo.gif)](https://mischegoss.github.io/exhale-agents/?tour)

Exhale is a fictional app for family caregivers. On Monday morning, 40 support tickets and a week of customer check-ins are waiting. By the time the team logs in, **5.4 hours of work is done or prepared**:

| Person | Workflow | Agent | What the agent did |
|---|---|---|---|
| Support lead | Support triage | Support agent | Answered routine tickets from the help center. Routed money, bugs and safety issues to the right person |
| Support lead | Support triage | Ops agent | Drafted refunds and deletions from the billing record. Tried to issue one refund itself, was refused by policy, and drafted it instead |
| Editor | Weekly insights | Insights agent | Turned check-ins into themes. Every quote is verified word for word against its source |

Two **skills** run before any model sees anything: [`pii-redact`](skills/pii-redact/SKILL.md) turns names and numbers into tokens like `[SIBLING_1]`, and [`safety-screen`](skills/safety-screen/SKILL.md) sends distress or medical questions to a person.

## Governance you can check

- **No personal data reaches a model.** Prompts are redacted, then re-checked on every turn, and the audit log holds tokens only.
- **Risky actions wait for a named person.** Each agent has a [policy file](policies/agents/) that lists its allowed tools and its limits. A guard checks every tool call, and only the named approver can approve: an engineer can't approve a refund.
- **Everything is logged and tested.** The audit log is hash-chained, so an edit is detected. Every pull request runs evals, a red-team suite and an LLM judge ([scorecard](https://mischegoss.github.io/exhale-agents/scorecard.html)).

The demo replays a [recorded Claude run](docs/how-it-works.md#recorded-real-runs). The policy checks still run live on replay.

## Run it

```bash
pip install -e ".[dev]"
python -m exhale serve     # http://127.0.0.1:8000, offline, no key needed
pytest                     # unit and integration tests, offline
python evals/run_all.py    # evals, red team and LLM judge (the same gate CI runs)
```

**More:** [How it works](docs/how-it-works.md) · [Sandbox](https://mischegoss.github.io/exhale-agents/playground.html) (caregiver app, engineer view, red team) · [Audit log](https://mischegoss.github.io/exhale-agents/audit.html) · Everything is fictional: no real person's data is used.
