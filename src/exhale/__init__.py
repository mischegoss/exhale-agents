"""Exhale: a fictional caregiver-stress SaaS run by governed agents, skills and workflows."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = ROOT / "policies"
DATA_DIR = ROOT / "data" / "synthetic"
PROMPT_DIR = ROOT / "prompts"
