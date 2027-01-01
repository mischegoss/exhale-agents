# Monday at Exhale

[![CI](https://github.com/mischegoss/exhale-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/mischegoss/exhale-agents/actions/workflows/ci.yml)

**A three-person team handles support, with help from AI agents. The agents do the routine work. A person approves refunds, deletions, and anything published.**

**[▶ Try the live demo](https://mischegoss.github.io/exhale-agents/?tour)** (it runs in your browser, with no sign-up and no API key)

[![Recording of the demo: an agent is blocked from issuing a refund, an engineer can't approve it, and the support lead approves it](docs/demo.gif)](https://mischegoss.github.io/exhale-agents/?tour)

Exhale is a fictional app for people who care for a family member. On Monday morning, 40 support tickets and 14 customer messages are waiting. When the team starts work, the agents have already finished or prepared **an estimated 5.4 hours of work**. The estimate uses assumed minutes for each task, minus the time people spend reviewing.

| Work | Agent in the demo | What the agent does | Who approves |
|---|---|---|---|
| Support tickets | Support agent | Answers routine questions from the help center. Sends everything else to a person | Support lead, or the engineer for bug reports |
| Refunds and deletions | Refund agent (`ops` in the code) | Checks the billing record and prepares the request. It tried to issue one refund itself and was blocked | Support lead |
| Customer feedback | Feedback agent (`insights` in the code) | Groups messages by topic and adds quotes. Each quote must match the customer's original words | Editor |

Two checks run on every message before the AI model reads it:

- **Hide personal data** ([`pii-redact`](skills/pii-redact/SKILL.md)) replaces known names, phone numbers, and IDs with labels such as `[SIBLING_1]`.
- **Safety check** ([`safety-screen`](skills/safety-screen/SKILL.md)) looks for signs of a crisis, emotional distress, medical questions, and attempts to change the agent's instructions. It sends those messages to a person.

## How people stay in control

- **Important actions wait for a specific person.** Each agent has a [policy file](policies/agents/) that lists the tools it can use. Every tool call is checked, and anything not on the list is blocked. Only the person named in the policy can approve an action. For example, an engineer can't approve a refund. Each approval applies only to the exact version the person approved.
- **More risk means less freedom.** High-risk agents can't have actions approved in advance. Refunds and deletions always wait for a person. These limits are in [`autonomy.yaml`](policies/autonomy.yaml), and a policy that breaks them won't load unless the exception is listed with a reason.
- **Every action is saved.** The audit log shows if someone edits or removes a record, because each record includes a hash of the one before it. It can't yet detect that the newest records were removed or that the whole file was rewritten.
- **Every code change is tested.** Automated tests, evals, and 25 simulated attacks run on every pull request. See the [test results](https://mischegoss.github.io/exhale-agents/scorecard.html).
- **The safeguards are mapped to standards.** [Controls](docs/controls.md) compares them with NIST AI RMF, ISO/IEC 42001, and OWASP, and lists what is missing.

## What to know about the results

- **The live demo doesn't use an AI model.** Fixed rules take its place, so you don't need an API key. The safety checks, approvals, and log are the real code.
- **The published test results also come from the fixed rules.** They show that the checks and approvals work, not how well a model writes. No run on Claude is recorded yet. You can [record one](docs/how-it-works.md#recorded-real-runs), or use your own Anthropic API key in the [caregiver app demo](https://mischegoss.github.io/exhale-agents/playground.html).
- **Two of the 25 simulated attacks get through.** They are names that aren't in the customer's profile, and phone numbers with the digits spaced out. Every report lists both.

## Run it

```bash
pip install -e ".[dev]"
python -m exhale serve     # open http://127.0.0.1:8000 (no API key needed)
pytest                     # unit and integration tests
python evals/run_all.py    # evals, simulated attacks, and the judge (the same check CI runs)
python -m exhale autonomy  # how often people approved, edited, or rejected each agent's work
```

**More:** [How it works](docs/how-it-works.md) · [Caregiver app demo](https://mischegoss.github.io/exhale-agents/playground.html) · [Audit log](https://mischegoss.github.io/exhale-agents/audit.html)

Everything here is fictional. No real person's data is used.
