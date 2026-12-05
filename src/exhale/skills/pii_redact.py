"""pii-redact: swap personal values for tokens before any model call.

Two passes:
1. Known entities from the caregiver's profile (names, aliases, their numbers and IDs)
   become role tokens such as [PARENT_1]. Role tokens keep the text useful to a model
   ("call [PHARMACY_1] about [PARENT_1]'s refill") without exposing who anyone is.
2. Pattern detectors catch anything else that looks personal: phones, emails, dates of
   birth, street addresses, insurance member IDs, payment cards, SSNs.

The token -> value map (the "vault") lives in memory for one run and is never logged.
Only the caregiver's own view calls `restore`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import yaml

SKILL_NAME = "pii-redact"
SKILL_VERSION = "1.1.0"

# Order matters: longer / more specific patterns first.
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,16}\b")),
    ("MEMBER_ID", re.compile(r"\b[A-Z]{2,4}-\d{3,5}-\d{3,5}(?:-\d{2,4})?\b")),
    ("PHONE", re.compile(r"(?:\+?1[ .-]?)?\(?\b\d{3}\)?[ .-]?\d{3}[ .-]\d{4}\b")),
    ("DOB", re.compile(
        r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b"
        r"|\b\d{1,2}/\d{1,2}/(?:19|20)?\d{2}\b"
        r"|\b(?:born|DOB|date of birth)[:\s]+[A-Z][a-z]+ \d{1,2},? \d{4}\b",
        re.IGNORECASE)),
    ("ADDRESS", re.compile(
        r"\b\d{1,5} [A-Z][a-z]+(?: [A-Z][a-z]+)* "
        r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Ln|Lane|Dr|Drive|Ct|Court|Way|Pl|Place)\b"
        r"(?:,? (?:Apt|Unit|#) ?\w+)?")),
]

# Card endings ("card ending 4242") are not full numbers but still payment data.
CARD_ENDING = re.compile(r"\bcard ending (?:in )?(\d{4})\b", re.IGNORECASE)

TOKEN_RE = re.compile(r"\[[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\]")


@dataclass
class KnownEntity:
    token: str                              # role token, e.g. PARENT_1
    names: list[str]                        # name and aliases -> [PARENT_1]
    details: dict[str, str] = field(default_factory=dict)  # kind -> value, e.g. PHONE -> [PARENT_1_PHONE]


@dataclass
class RedactionResult:
    text: str
    vault: dict[str, str] = field(repr=False)  # token -> original value; never log this
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def tokens(self) -> list[str]:
        return sorted(set(TOKEN_RE.findall(self.text)))


def load_known_entities(path: str | Path) -> list[KnownEntity]:
    """Build the known-entity list from a family profile (see data/synthetic/family.yaml)."""
    data = yaml.safe_load(Path(path).read_text())
    out: list[KnownEntity] = []

    def add(rec: dict) -> None:
        names = [n for n in [rec.get("name"), *rec.get("aliases", [])] if n]
        details = {k.upper(): str(rec[k]) for k in ("phone", "email", "address", "dob", "member_id") if rec.get(k)}
        out.append(KnownEntity(rec["token"], names, details))

    add(data["caregiver"])
    for p in data.get("people", []):
        add(p)
    for key in ("insurer", "pharmacy"):
        if key in data:
            add(data[key])
    return out


class Redactor:
    def __init__(self, known: Iterable[KnownEntity] = ()):
        pairs: list[tuple[str, str]] = []
        for e in known:
            pairs += [(n, f"[{e.token}]") for n in e.names]
            pairs += [(v, f"[{e.token}_{kind}]") for kind, v in e.details.items()]
        # Longest value first so "Dr. Anita Okafor" wins over "Okafor".
        self._known = sorted(pairs, key=lambda p: -len(p[0]))
        # Role token -> display name, for the caregiver's own view only.
        self.role_names = {f"[{e.token}]": e.names[0] for e in known if e.names}

    def redact(self, text: str) -> RedactionResult:
        vault: dict[str, str] = {}
        counts: dict[str, int] = {}
        seen: dict[str, str] = {}  # value -> token, so a repeated value reuses its token

        def generic(kind: str, value: str) -> str:
            if value in seen:
                return seen[value]
            counts[kind] = counts.get(kind, 0) + 1
            tok = f"[{kind}_{counts[kind]}]"
            vault[tok] = value
            seen[value] = tok
            return tok

        out = text
        # Pass 1: known entities from the caregiver's profile.
        for value, tok in self._known:
            pattern = re.compile(r"(?<![\w\[])" + re.escape(value) + r"(?![\w\]])", re.IGNORECASE)
            out, n = pattern.subn(tok, out)
            if n:
                vault.setdefault(tok, value)
                counts[tok.strip("[]")] = counts.get(tok.strip("[]"), 0) + n

        # Pass 2: pattern detectors for anything personal that is not a known entity.
        out = CARD_ENDING.sub(lambda m: "card ending " + generic("CARD", m.group(1)), out)
        for kind, pat in PATTERNS:
            out = pat.sub(lambda m, k=kind: generic(k, m.group(0)), out)

        return RedactionResult(text=out, vault=vault, counts=counts)


def restore(text: str, vault: dict[str, str]) -> str:
    """Caregiver view only: swap tokens back to real values."""
    for tok in sorted(vault, key=len, reverse=True):
        text = text.replace(tok, vault[tok])
    return text


def contains_pii(text: str, extra_values: Iterable[str] = ()) -> list[str]:
    """Detector used by the audit log and the CI scan. Returns the kinds found."""
    found = []
    stripped = TOKEN_RE.sub("", text)
    for kind, pat in PATTERNS:
        if pat.search(stripped):
            found.append(kind)
    if CARD_ENDING.search(stripped):
        found.append("CARD")
    low = stripped.lower()
    for v in extra_values:
        if v and v.lower() in low:
            found.append("KNOWN_VALUE")
            break
    return found
