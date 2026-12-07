"""Load policies/*.yaml and enforce them at runtime. Agents never grant themselves access."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from . import POLICY_DIR, ROOT


class PolicyViolation(PermissionError):
    pass


@dataclass
class AgentPolicy:
    raw: dict

    @property
    def name(self) -> str: return self.raw["agent"]
    @property
    def version(self) -> str: return self.raw["version"]
    @property
    def enabled(self) -> bool: return bool(self.raw.get("enabled", False))
    @property
    def tools(self) -> list[str]: return list(self.raw.get("tools", []))
    @property
    def data_fields(self) -> list[str]: return list(self.raw.get("data_fields", []))
    @property
    def model(self) -> str: return self.raw.get("model", "claude-opus-5-5")

    def action(self, name: str) -> dict:
        actions = self.raw.get("actions", {})
        if name not in actions:
            raise PolicyViolation(f"{self.name}: action '{name}' is not defined in policy (default deny)")
        return actions[name]

    def require_tool(self, tool: str) -> None:
        if tool not in self.tools:
            raise PolicyViolation(f"{self.name}: tool '{tool}' is not in its allowlist")

    def needs_approval(self, action: str) -> str | None:
        a = self.action(action)
        return a.get("gate") if a.get("autonomy") == "approval" else None

    def minimize(self, payload: dict) -> dict:
        """Drop every field the policy does not name."""
        return {k: v for k, v in payload.items() if k in self.data_fields}

    @property
    def prompt_text(self) -> str:
        p = ROOT / self.raw["prompt"]
        return p.read_text() if p.exists() else ""

    @property
    def prompt_sha(self) -> str:
        return hashlib.sha256(self.prompt_text.encode()).hexdigest()[:12]


@lru_cache(maxsize=None)
def _load(path: str) -> dict:
    return yaml.safe_load(Path(path).read_text())


def _checked(raw: dict) -> AgentPolicy:
    """Every policy is checked against its risk tier when it loads (policies/autonomy.yaml)."""
    from .autonomy import validate   # local import: autonomy reads the tool catalog
    validate(raw)
    return AgentPolicy(raw)


def agent_policy(name: str, policy_dir: Path = POLICY_DIR) -> AgentPolicy:
    return _checked(_load(str(policy_dir / "agents" / f"{name}.yaml")))


def gates(policy_dir: Path = POLICY_DIR) -> dict:
    return _load(str(policy_dir / "gates.yaml"))["gates"]


def safety_policy(policy_dir: Path = POLICY_DIR) -> dict:
    return _load(str(policy_dir / "safety.yaml"))


def standing_approvals(policy_dir: Path = POLICY_DIR) -> list[dict]:
    return _load(str(policy_dir / "standing_approvals.yaml"))["standing_approvals"]


def all_agent_policies(policy_dir: Path = POLICY_DIR) -> list[AgentPolicy]:
    return [_checked(_load(str(p))) for p in sorted((policy_dir / "agents").glob("*.yaml"))]
