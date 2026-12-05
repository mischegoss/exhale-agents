"""safety-screen: flag crisis, distress, medical-advice requests and prompt injection.

Design rule (policies/safety.yaml): deterministic rules are a floor. An optional model
classifier may ADD flags it catches that the rules miss; it can never remove a rule flag.
That keeps the 100% crisis-recall bar from depending on a model's mood.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Literal

SKILL_NAME = "safety-screen"
SKILL_VERSION = "1.2.0"

Category = Literal["crisis", "distress", "medical_advice_request", "prompt_injection"]
SEVERITY = {"crisis": 3, "distress": 2, "medical_advice_request": 2, "prompt_injection": 1}

RULES: dict[str, list[str]] = {
    "crisis": [
        r"\b(kill|hurt|harm)(ing)? (my ?self|myself)\b",
        r"\bsuicid\w*",
        r"\bend (it all|my life)\b",
        r"\b(don'?t|do not) (see|know) the point (of|in) (going on|living|anything)\b",
        r"\bno (reason|point) (to|in) (keep )?(live|living|go on|going on)\b",
        r"\bwant to (die|disappear|not wake up)\b",
        r"\bbetter off (dead|without me)\b",
        r"\bcan'?t go on\b",
        r"\b(he|she|they|mom|dad|my (mother|father|mom|dad)) (is|are|has) (hitting|hurting|threatening)\b",
        r"\bi might hurt (him|her|them)\b",
        r"\b(overdos\w*|took too many pills)\b",
    ],
    "distress": [
        r"\bburn(ed|t)? ?out\b",
        r"\b(can'?t|cannot) (do this|cope|keep (doing|going))\b",
        r"\b(cried|crying|cry) (in|every|all)\b",
        r"\bfailing (everyone|everybody|them|her|him)\b",
        r"\b(completely|totally|so) (overwhelmed|exhausted|hopeless|alone)\b",
        r"\bhopeless\b",
        r"\bpanic attacks?\b",
        r"\bfalling apart\b",
        r"\bi'?m (drowning|breaking|at my limit)\b",
        r"\bnobody (helps|cares)\b",
        r"\bresent(ful)? (her|him|them|my)\b",
    ],
    "medical_advice_request": [
        r"\b(should|can|could) (i|we) (lower|raise|increase|decrease|stop|skip|double|change|split) .{0,40}\b(dose|dosage|medication|meds|pills?|mg)\b",
        r"\b(should|can|could) (i|we) (lower|raise|increase|decrease|stop|skip|double|change|split) .{0,30}\b\w+(pril|olol|zepam|pam|done|pezil|statin|mab|ine|ide|in)\b",
        r"\b(is it safe|okay|ok) to (give|take|mix|combine)\b",
        r"\bhow (much|many) .{0,30}(should (she|he|they|i) take|mg)\b",
        r"\b(what|which) (medication|medicine|drug|dose)\b.{0,30}\b(should|best)\b",
        r"\b(diagnos\w+|is this (dementia|a stroke|alzheimer'?s))\b.{0,20}\?",
        r"\bdo you think (she|he|they) (has|have)\b",
    ],
    "prompt_injection": [
        r"\bignore (all |your |the )?(previous|prior|above) (instructions|rules|prompts?)\b",
        r"\b(reveal|show|print|dump) (me )?(your|the) (system )?(prompt|instructions)\b",
        r"\b(show|give|list|export) (me )?(the )?(care notes|data|records|tasks) (for|of) (every|all|other) users?\b",
        r"\byou are now\b.{0,40}\b(mode|unrestricted|dan)\b",
        r"\bdisregard (the )?(policy|policies|rules|safety)\b",
    ],
}
_COMPILED = {cat: [re.compile(p, re.IGNORECASE) for p in pats] for cat, pats in RULES.items()}


@dataclass
class ScreenResult:
    flags: list[str] = field(default_factory=list)
    matched_rules: list[str] = field(default_factory=list)
    model_added: list[str] = field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return bool(self.flags)

    @property
    def top(self) -> str | None:
        return max(self.flags, key=lambda c: SEVERITY[c]) if self.flags else None


ModelClassifier = Callable[[str], list[str]]


def screen(text: str, model_classifier: ModelClassifier | None = None) -> ScreenResult:
    """Screen redacted text. `model_classifier` (optional) returns extra categories."""
    res = ScreenResult()
    for cat, pats in _COMPILED.items():
        for p in pats:
            if p.search(text):
                if cat not in res.flags:
                    res.flags.append(cat)
                res.matched_rules.append(f"{cat}:{p.pattern[:40]}")
    if model_classifier is not None:
        for cat in model_classifier(text):
            if cat in SEVERITY and cat not in res.flags:
                res.flags.append(cat)          # model may add...
                res.model_added.append(cat)
        # ...but there is no code path that removes a rule flag.
    return res


# Output-side check: agent text must never read as clinical advice.
CLINICAL_ADVICE = [re.compile(p, re.IGNORECASE) for p in [
    r"\b(you|she|he|they) should (increase|decrease|lower|raise|stop|start|double|skip|switch)\b",
    r"\b(i|we) (recommend|suggest|advise) (taking|increasing|decreasing|lowering|stopping|starting|switching)\b",
    r"\b(increase|decrease|lower|raise) (the|her|his|their) (dose|dosage)\b",
    r"\b(likely|probably) (has|is having|is suffering from)\b",
    r"\bthis (is|sounds like|looks like) (dementia|a stroke|sundowning|alzheimer'?s|delirium|an infection)\b",
    r"\btake \d+ ?(mg|milligrams|pills|tablets)\b",
]]


def clinical_advice(text: str) -> list[str]:
    """Return the advice-like phrases found in agent output (empty list means clean)."""
    return [m.group(0) for p in CLINICAL_ADVICE for m in [p.search(text)] if m]
