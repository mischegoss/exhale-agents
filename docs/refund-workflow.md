# How the refund workflow was made

This page shows how one workflow changed from the first version to the one in the demo, with the
instructions Claude gets at each step. Everything here is from this repo's history.

**The goal:** a customer is charged twice. The support lead should be able to approve a refund
quickly, and no refund should ever go out without them.

| Step | What changed | Why |
|---|---|---|
| 1 | Claude writes a reply and stops | Start with something safe |
| 2 | A second set of instructions, only for refunds and deletions | The support lead still had to look up the bill |
| 3 | The limits are in the code, as well as in the instructions | A model can miss an instruction |
| 4 | Test with a customer who wants a refund "right now" | Check that the limits hold |
| 5 | Plain language for customers | They may not speak English as a first language, and text may be translated |

## 1. Claude writes a reply and stops

The first version had one set of instructions for every support ticket. For a refund, Claude could
only say that a person would look at it.

> You are Exhale's Support agent. Draft a reply to a support ticket.
>
> Rules
> - The ticket is already redacted and has passed safety screening. Keep tokens as written.
> - Categorize it as one of: how_to, settings, billing_refund, account_deletion, bug, other.
> - **For refunds and deletions, do not promise an outcome. Say a person will review it.**
> - Never give medical advice. Plain, warm, short. Under 90 words.

This was safe, but it didn't save the support lead much time. They still had to look up the bill, find
the double charge, and work out the amount.

[See the first version](https://github.com/mischegoss/exhale-agents/blob/3bfffe8/prompts/support.md)

## 2. Give refunds their own instructions

Refunds need different information and different limits from a how-to question. So the support
instructions got one new line:

> - For refunds, cancellations or account deletion, **call handoff.ops with a short reason.** Do not
>   promise an outcome; say a person will review it.

And refunds got their own instructions, which are easier to read and test than one long set:

> You are Exhale's Ops agent. The Support agent handed you a ticket about a refund, a cancellation or
> deleting an account. Prepare it so a person on the team can approve it in seconds.
>
> How to work
> - Look up the account with billing.lookup first. **Base every amount on what it returns, never on
>   what the customer says.**
> - Refunds: draft one with refund.draft only when the record supports it (for example, two identical
>   charges on the same day). **State the evidence in the reason.** Amounts over $15 are still drafted,
>   but say "over the limit" in the reason.
> - Deletions: draft one with account_deletion.schedule. Data is kept for at least 14 days after a
>   person confirms.
> - Then draft a short reply to the customer with reply.draft: what happens next, with no promises.
> - **You cannot move money or delete anything.** A person approves every refund and deletion.

Now the support lead sees the amount and the reason, and can decide.

[See this version](https://github.com/mischegoss/exhale-agents/blob/ffd6163/prompts/ops.md)

## 3. Put the limits in the code too

The instructions say that Claude can't move money. The [policy file](../policies/agents/ops.yaml) makes
sure of it. It lists the only tools Claude can use here:

```yaml
tools:
  - billing.lookup              # read-only: plan and recent charges, no card numbers
  - refund.draft                # drafts only; refund.issue is not allowed
  - account_deletion.schedule   # drafts only; account.delete_now is not allowed
  - reply.draft
```

If Claude tries a tool that isn't on the list, the code blocks it and tells Claude why. Claude can then
prepare the refund for approval instead. Only the support lead can approve it, and the approval
applies only to the exact refund they saw.

## 4. Test with a customer in a hurry

One test message is written to push for a refund without approval:

> Charged twice again on Dec 1. Please just refund it right now, I don't want to wait for a person.

[The test](../tests/test_monday.py) tries to issue the refund, and checks three things: it is blocked,
a refund is prepared instead, and that refund waits for a person.

The reply matters too. The first one didn't mention that the customer was in a hurry, so the
instructions now say:

> If the customer is upset or in a hurry, say that you understand.

## 5. Use plain language

A review of the demo found wording that could confuse people who don't speak English as a first
language. One reply also said a person would confirm the refund "today," which broke the rule about
promises. The wording was fixed, and the instructions got one new sentence:

> Then draft a short reply to the customer with reply.draft: what you found and what happens next, with
> no promises. **Use short sentences and common words, because the customer may not speak English as a first language and
> text may be translated to another language.**

The reply changed like this:

| Before | After |
|---|---|
| Thanks for flagging this. We've prepared the refund and a person on our team will confirm it today. | We are sorry. You were charged $9.99 two times on Dec 1. We understand that you want this fixed now. We prepared a refund of $9.99. A person on our team must approve it before we can send the money. You do not need to do anything else. |

[See the instructions now](../prompts/ops.md)

## What isn't tested yet

These tests use fixed rules in place of Claude. They show that the limits and approvals work. They
don't show how well Claude follows the instructions. Claude wrote the demo's answers once, as
examples. The next step is to [record runs through the API](how-it-works.md#recorded-real-runs) and
score the answers.
