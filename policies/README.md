# Policies as code

Everything an agent is allowed to do is written down here, in YAML, and enforced at runtime by
`src/exhale/policy.py`. Agents never decide their own permissions. A change to any file in this
folder ships only through a pull request that passes the full eval suite (see `CODEOWNERS` and
`.github/workflows/ci.yml`).

| File | What it controls |
|---|---|
| `agents/*.yaml` | Per agent: the tools it may call (least privilege), the data fields it may see, which actions need a person, and its kill switch |
| `gates.yaml` | Every human gate: what triggers it and who approves |
| `pii.yaml` | Which entity types are redacted before any model call, the token format, and retention |
| `safety.yaml` | What safety-screen flags, the crisis resources shown at once, and the rule that a model can never lower a deterministic flag |
| `standing_approvals.yaml` | Low-risk repeats a caregiver has pre-approved, with limits. High-risk actions are never eligible |

Rules that hold for every agent, enforced in code, not by prompt:

1. **Default deny.** A tool that is not listed in the agent's policy cannot be called. The attempt is logged as a violation.
2. **No irreversible action without a person.** Sending outside Exhale, paying, ordering, publishing, refunding and deleting are gated.
3. **Redact before the model.** Prompts are built only from redacted text. The audit log rejects any record that contains raw PII.
4. **Safety first, model second.** Deterministic safety rules run before and after the model. The model may add a flag; it can never remove one.
5. **Kill switch.** `enabled: false` routes all of that agent's work to the human queue.
