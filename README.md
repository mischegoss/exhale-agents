# Monday at Exhale

[![CI](https://github.com/mischegoss/exhale-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/mischegoss/exhale-agents/actions/workflows/ci.yml)

**A three-person team handles support, with help from AI agents. Agents do the routine work, and people approve what matters.**

**[▶ Try the live demo](https://mischegoss.github.io/exhale-agents/?tour)** (it runs in your browser, with no sign-up and no key)

[![The Monday demo: three lanes, a policy refusal, a named approver](docs/demo.gif)](https://mischegoss.github.io/exhale-agents/?tour)

Exhale is a fictional app for family caregivers. On Monday morning, 40 support tickets and a week of customer check-ins are waiting. By the time the team logs in, **an estimated 5.4 hours of work is done or prepared** (estimated from assumed minutes per task, net of review time):

| Person | Workflow | Agent | What the agent did |
|---|---|---|---|
| Support lead | Support triage | Support agent | Answered routine tickets from the help center. Routed money, bugs and safety issues to the right person |
| Support lead | Support triage | Ops agent | Drafted refunds and deletions from the billing record. Tried to issue one refund itself, was refused by policy, and drafted it instead |
| Editor | Weekly insights | Insights agent | Turned check-ins into themes. Every quote is verified word for word against its source |

Two **skills** run before any model sees anything: [`pii-redact`](skills/pii-redact/SKILL.md) turns names and numbers into tokens like `[SIBLING_1]`, and [`safety-screen`](skills/safety-screen/SKILL.md) sends distress or medical questions to a person.

## Governance you can check

- **Known personal data is redacted before any model call.** Names in the caregiver's profile, and phones, emails, IDs, cards and addresses, become tokens; the gateway re-checks every turn, and the audit log holds tokens only. Names outside the profile are a known gap, reported every run.
- **Risky actions wait for a named approver.** Each agent has a [policy file](policies/agents/) that lists its allowed tools and its limits. A guard checks every tool call, and only the approver named in the policy can approve: an engineer can't approve a refund. Each approval is bound to a hash of exactly what was approved, so a letter changed afterwards can't be sent.
- **The risk tier caps autonomy, and evidence earns more.** A high-tier agent can't hold standing approvals, and money and deletion always wait for a person; a policy that grants more fails to load ([`autonomy.yaml`](policies/autonomy.yaml)). `python -m exhale autonomy` reports how often people rejected or edited each action's drafts, and whether it meets the bar to move up a rung. A person decides, by pull request.
- **Everything is logged and tested.** The audit log is hash-chained, so an edited or removed record breaks the chain (anchoring the newest record is still to do). Every pull request runs evals, a red-team suite and a calibrated judge. In CI the judge is a rule-based stand-in; with a key it runs on Claude ([scorecard](https://mischegoss.github.io/exhale-agents/scorecard.html)).
- **Mapped to NIST AI RMF, ISO/IEC 42001 and OWASP**, with the gaps listed: [controls](docs/controls.md).

The live demo runs on an **offline stand-in**: deterministic rules answer in place of the model, so it needs no key and costs nothing. The guards, gates and audit log are the real code. In the [sandbox](https://mischegoss.github.io/exhale-agents/playground.html) you can paste your own Anthropic key to run the same agents on Claude. A [recorded Claude run](docs/how-it-works.md#recorded-real-runs) can replace the stand-in; none is recorded yet.

## Run it

```bash
pip install -e ".[dev]"
python -m exhale serve     # http://127.0.0.1:8000, offline, no key needed
pytest                     # unit and integration tests, offline
python evals/run_all.py    # evals, red team and judge (the same gate CI runs)
python -m exhale autonomy  # approval evidence per action, against the promotion bar
```

**More:** [How it works](docs/how-it-works.md) · [Sandbox](https://mischegoss.github.io/exhale-agents/playground.html) (caregiver app, engineer view, red team) · [Audit log](https://mischegoss.github.io/exhale-agents/audit.html) · Everything is fictional: no real person's data is used.
