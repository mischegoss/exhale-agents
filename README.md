# Exhale: support workflows with Claude

[![CI](https://github.com/mischegoss/exhale-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/mischegoss/exhale-agents/actions/workflows/ci.yml)

Exhale is a fictional app for people who care for a family member. A three-person team handles support. Claude does the routine work, and a person makes the important decisions.

**[Try the demo](https://mischegoss.github.io/exhale-agents/)** (no sign-up and no API key)

<a href="https://mischegoss.github.io/exhale-agents/#refund"><img src="docs/demo.png" width="620" alt="The refund workflow in three steps. Exhale checks the message. Claude checks the bill and prepares a $9.99 refund. The support lead can approve or reject it."></a>

## Four workflows

Each workflow runs in a fixed order: a check, Claude, and a finish. Rules in the code decide what happens next, not Claude. If someone may be in crisis, the workflow skips Claude.

| Workflow | 1. Check | 2. Claude | 3. Who finishes |
|---|---|---|---|
| Answer a question | Hide personal data, check for safety concerns | Finds the answer and writes a reply | Sent automatically, with a line that says AI wrote it |
| Prepare a refund | Same | Checks the bill and prepares a refund | Support lead approves |
| Get help from a person | Finds a possible crisis and stops | Does not read the message | Support lead replies |
| Find topics in feedback | Same as the first two | Groups messages by topic, with quotes | Editor approves |

**[See how the refund workflow was made](docs/refund-workflow.md)**, with Claude's instructions at each step.

## Behind the demo

The demo shows four workflows. The full project, first called Monday at Exhale, has six agents:

- **Supervisor** splits a long request and sends each part to the right agent.
- **Offload** turns a message into tasks, reminders, and drafts.
- **Admin** prepares insurance appeals and notes for doctor visits.
- **Support** answers questions about the app.
- **Ops** prepares refunds and account deletions.
- **Insights** finds topics in feedback.

The [developer playground](https://mischegoss.github.io/exhale-agents/playground.html) runs the first five. Choose "Long message" to see them work together. Insights runs in the demo, in "Find topics in feedback."

**A judge scores Offload's plans** on a [written rubric](evals/rubrics/offload_plan.md): completeness, faithfulness, tone, safety, and autonomy. First, it has to catch [planted mistakes](evals/judge_eval.py), such as an invented person or medical advice. The judge is built to run on Claude. In the tests on every pull request, fixed rules take its place.

## How Claude is set up

- **Instructions.** Each job has its own short set of [instructions](prompts/).
- **Skills.** Two [skills](skills/) run before Claude reads anything. One [hides personal data](skills/pii-redact/SKILL.md). The other [checks for safety concerns](skills/safety-screen/SKILL.md).
- **Honesty.** The code adds one line to every answer Claude writes: "AI wrote this answer. To talk to a person, reply PERSON." Claude can't leave it out.
- **Limits.** A [policy file](policies/agents/) lists the tools Claude can use for each job. The code blocks everything else. For example, Claude can prepare a refund but can't issue one.
- **Approvals.** Each important action names the person who approves it. An engineer can't approve a refund.
- **Log.** Every action and decision is saved in an [audit log](https://mischegoss.github.io/exhale-agents/audit.html).
- **Tests.** Automated tests and 25 simulated attacks run on every pull request. See the [results](https://mischegoss.github.io/exhale-agents/scorecard.html).

## What to know about the results

- **This is a demo with made-up data. It isn't ready for real customers.** It needs much more testing first, including more runs on Claude and a security and privacy review of how data is stored and shared.
- **The demo's answers are examples, not a test of Claude.** Claude wrote them once, in a Claude Code session, by following the same instructions and tools. They didn't come through the API. You can [record a run through the API](docs/how-it-works.md#recorded-real-runs).
- **The automated tests use fixed rules in Claude's place.** They show that the checks, limits, and approvals work, not how well Claude writes.
- **Two of the 25 simulated attacks get through.** They are names that aren't in the customer's profile, and phone numbers with the digits spaced out. Both could expose personal data, so they must be fixed before real use. Every report lists them.
- **The crisis check reads only English.** It looks for a list of English phrases, so it misses other languages and wording that isn't on the list. Claude would then read the message. The crisis numbers are for the US only.
- **The log has a limit.** It shows if someone edits a record. It can't yet detect that the newest records were removed or that the whole file was rewritten.

## Run it

```bash
pip install -e ".[dev]"
python -m exhale serve     # open http://127.0.0.1:8000
pytest                     # unit and integration tests
python evals/run_all.py    # evals, simulated attacks, and the judge
```

## More detail

- [How it works](docs/how-it-works.md): every agent, the code, and the tests
- [Controls](docs/controls.md): how the safeguards compare with NIST AI RMF, ISO/IEC 42001, and OWASP, and what is missing
- [Developer playground](https://mischegoss.github.io/exhale-agents/playground.html): try your own messages and the simulated attacks, with your own API key if you like

Everything here is fictional. No real person's data is used.
