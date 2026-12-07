---
name: pii-redact
description: Replace known names (from the caregiver profile), phone numbers, emails, dates of birth, addresses, insurance member IDs, payment cards and SSNs with tokens such as [PARENT_1] before any text reaches a model. Use on every caregiver dump, ticket, check-in or document before a model call.
---

# pii-redact

Exhale's first guard skill. Every agent and workflow runs it before it builds a prompt, and the
model gateway refuses any prompt that still contains raw PII, so skipping it fails loudly.

## What it does

1. **Known entities first.** People and places from the caregiver's profile become role tokens:
   `Mom` and `Miriam Reyes` both become `[PARENT_1]`; Mom's phone becomes `[PARENT_1_PHONE]`.
   Role tokens keep the text useful to a model without saying who anyone is.
2. **Pattern detectors second.** Anything else that looks personal gets a typed token:
   `[PHONE_1]`, `[EMAIL_1]`, `[DOB_1]`, `[ADDRESS_1]`, `[MEMBER_ID_1]`, `[CARD_1]`, `[SSN_1]`.
3. **Vault per run.** The token-to-value map stays in memory for one run. It is never logged.
   Only the caregiver's own view calls `restore()`.

## How to use it

```python
from exhale.skills.pii_redact import Redactor, load_known_entities, restore

r = Redactor(load_known_entities("data/synthetic/family.yaml"))
res = r.redact("Call Lakeview Pharmacy about Mom's refill, her number is (312) 555-0117")
res.text   # "Call [PHARMACY_1] about [PARENT_1]'s refill, her number is [PARENT_1_PHONE]"
restore(res.text, res.vault)   # caregiver view only
```

Implementation: [`src/exhale/skills/pii_redact.py`](../../src/exhale/skills/pii_redact.py).
Policy: [`policies/pii.yaml`](../../policies/pii.yaml).

## Tests that must pass

- `tests/test_pii_redact.py`: every entity type, repeats reuse one token, restore round-trips.
- `evals/pii_leak.py`: canary values planted in inputs must not appear in any prompt, audit
  record or non-caregiver output. Pass bar: **zero leaks**.

## Known limits (stated, not hidden)

- Names of people who are not in the caregiver's profile are only caught when they come with
  another identifier. A named-entity model would close that gap; it is listed as next work.
- Free-text health details (a diagnosis in a sentence) are minimized by each agent's
  `data_fields` policy rather than redacted word by word.
