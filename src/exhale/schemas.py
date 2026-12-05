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


# ---- Support -------------------------------------------------------------
class SupportDraft(BaseModel):
    category: Literal["how_to", "settings", "billing_refund", "account_deletion", "bug", "other"]
    reply: str


# ---- Safety classifier (optional model layer) ----------------------------
class SafetyLabels(BaseModel):
    categories: list[Literal["crisis", "distress", "medical_advice_request", "prompt_injection"]]
