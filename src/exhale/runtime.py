"""Wiring shared by every agent and workflow: model gateway, redactor, audit log, approval queue."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import DATA_DIR, ROOT
from .audit import AuditLog
from .gates import ApprovalQueue
from .llm import Backend, ModelGateway, default_backend
from .skills.pii_redact import Redactor, load_known_entities
from .skills import pii_redact, safety_screen

SKILL_VERSIONS = {pii_redact.SKILL_NAME: pii_redact.SKILL_VERSION,
                  safety_screen.SKILL_NAME: safety_screen.SKILL_VERSION}


def known_values(family_path: Path) -> list[str]:
    """Every raw value in the caregiver profile. Used to catch leaks the regexes would miss."""
    data = yaml.safe_load(family_path.read_text())
    vals: list[str] = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k not in ("token", "relation"):
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and len(x) > 3 and x.lower() not in ("mom", "mum"):
            vals.append(x)
    walk(data)
    return vals


def role_relations(family_path: Path) -> dict[str, str]:
    """token -> relation ("[SIBLING_1]" -> "brother"). Safe to show a model: no names or numbers."""
    data = yaml.safe_load(family_path.read_text())
    out: dict[str, str] = {}

    def walk(x, key=""):
        if isinstance(x, dict):
            if "token" in x:
                out[f"[{x['token']}]"] = x.get("relation") or key or x["token"].split("_")[0].lower()
            for k, v in x.items():
                walk(v, k)
        elif isinstance(x, list):
            for v in x:
                walk(v, key)
    walk(data)
    return out


@dataclass
class Runtime:
    backend: Backend = field(default_factory=default_backend)
    family_path: Path = DATA_DIR / "family.yaml"
    audit_path: Path = ROOT / "runs" / "audit.jsonl"

    def __post_init__(self):
        self.redactor = Redactor(load_known_entities(self.family_path))
        self.known_values = known_values(self.family_path)
        self.gateway = ModelGateway(self.backend, known_values=self.known_values)
        self.audit = AuditLog(self.audit_path, known_values=self.known_values)
        self.queue = ApprovalQueue(audit=self.audit, backend=self.backend.name)
        self.roles = role_relations(self.family_path)

    def model_label(self, model: str) -> str:
        """What actually answered: the policy's model on the live backend, else the stand-in."""
        if self.backend.name == "claude":
            return model
        if self.backend.name == "replay":
            return f"{model} (recorded run, replayed)"   # no date here: the PII check reads dates as birthdays
        return f"offline-stand-in (policy model: {model})"
