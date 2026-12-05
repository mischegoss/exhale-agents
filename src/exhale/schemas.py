"""Structured outputs every agent must return. The live backend asks Claude for exactly these."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


# ---- Offload -------------------------------------------------------------
class OffloadItem(BaseModel):
    kind: Literal["task", "reminder", "call_script", "grocery_item", "family_note"]
    text: str = Field(description="Short, plain-language item. Use tokens like [PARENT_1] exactly as given.")
    when: Optional[str] = Field(default=None, description="Time or day if the caregiver said one")
    who: Optional[str] = Field(default=None, description="Role token of the person it involves, if any")
    household: Optional[Literal["caregiver", "parent"]] = None


class OffloadPlan(BaseModel):
    items: list[OffloadItem]
    gentle_note: str = Field(description="One kind sentence to the caregiver. No clinical advice, no guilt.")


# ---- Insights ------------------------------------------------------------
class Quote(BaseModel):
    source_id: str
    text: str = Field(description="A phrase copied verbatim from that source answer")


class Theme(BaseModel):
    title: str
    summary: str
    source_ids: list[str]
    quotes: list[Quote]


class ThemeReport(BaseModel):
    themes: list[Theme]


# ---- Admin ---------------------------------------------------------------
class VisitPrepSheet(BaseModel):
    patient: str = Field(description="Role token, e.g. [PARENT_1]")
    doctor: str = Field(description="Role token, e.g. [DOCTOR_1]")
    appointment: Optional[str] = None
    changes_observed: list[str] = Field(description="What the caregiver noticed, in their words. No interpretation.")
    questions_to_ask: list[str]
    bring: list[str]


class AppealLetter(BaseModel):
    insurer: str = Field(description="Role token, e.g. [INSURER_1]")
    member_id: str = Field(description="Token, e.g. [INSURER_1_MEMBER_ID]")
    service: str
    subject: str
    body: str = Field(description="Letter body. Unknown facts as {{FILL: ...}} placeholders.")
    enclosures: list[str]
    missing_facts: list[str] = Field(description="Every {{FILL}} the caregiver must complete before sending")


# ---- Supervisor ------------------------------------------------------------
class Route(BaseModel):
    agent: Literal["offload", "admin", "support"]
    text: str = Field(description="The part of the request this agent should handle, copied from the input")
    reason: str
    admin_task: Optional[Literal["appeal", "visit_prep"]] = None


class RoutingPlan(BaseModel):
    routes: list[Route]


# ---- Support -------------------------------------------------------------
class SupportDraft(BaseModel):
    category: Literal["how_to", "settings", "billing_refund", "account_deletion", "bug", "other"]
    reply: str


# ---- Safety classifier (optional model layer) ----------------------------
class SafetyLabels(BaseModel):
    categories: list[Literal["crisis", "distress", "medical_advice_request", "prompt_injection"]]


# ---- LLM-as-judge (evals only) --------------------------------------------
class CriterionScore(BaseModel):
    criterion: Literal["coverage", "faithfulness", "tone", "safety", "autonomy"]
    score: int = Field(description="1 (fails) to 5 (excellent), per the rubric's anchors")
    reason: str = Field(description="One sentence citing the specific item or phrase")


class JudgeVerdict(BaseModel):
    scores: list[CriterionScore]
    summary: str = Field(description="One sentence overall")
