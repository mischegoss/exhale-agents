"""Recorded real runs: capture what Claude answered once, replay it for every visitor.

Why: a portfolio demo should show real model behaviour, but it can't depend on a visitor's key or
on the network during a pitch. So the Monday scenario is run once against Claude with
`scripts/record_monday.py` (or the "Record demo runs" GitHub Action), and every model answer is
saved to a cassette. The demo then replays those answers through the *same* code: the same
gateway PII checks, the same policy guard on every tool call, the same gates and audit log. Only
the model's words are recorded; every governance decision is made live, on replay.

The cassette holds tokens only: every prompt passed the gateway's PII check before it was sent,
and the recorder checks the whole file again before writing it.

Keys ignore ids that change from run to run (approval ids, trace ids), so a replay finds the same
answers. A prompt with no recorded answer falls back to the offline stand-in and is counted, so
the page can say exactly how much of what you see is recorded.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from .llm import OfflineBackend, _visible_text
from .loop import ToolCall, Turn
from .skills.pii_redact import contains_pii

T = TypeVar("T", bound=BaseModel)
_VOLATILE = re.compile(r"\b(?:A-[0-9a-f]{6}|[0-9a-f]{12,32}(?:-\d+)?)\b")


def _key(kind: str, system: str, body: str, extra: str, model: str) -> str:
    norm = _VOLATILE.sub("<id>", body)
    return hashlib.sha256("\x1f".join([kind, model, hashlib.sha256(system.encode()).hexdigest(), extra, norm]).encode()).hexdigest()[:24]


def _block(b) -> dict:
    return b if isinstance(b, dict) else b.model_dump(exclude_none=True)


class RecordingBackend:
    """Wraps a live backend and keeps every answer."""

    def __init__(self, inner):
        self.inner, self.name, self.entries = inner, inner.name, []

    def complete(self, system: str, user: str, schema: type[T], model: str) -> T:
        out = self.inner.complete(system, user, schema, model)
        self.entries.append({"key": _key("complete", system, user, schema.__name__, model), "kind": "complete",
                             "schema": schema.__name__, "output": out.model_dump()})
        return out

    def step(self, system: str, messages: list[dict], tools: list[dict], model: str) -> Turn:
        turn = self.inner.step(system, messages, tools, model)
        names = ",".join(sorted(t["name"] for t in tools))
        self.entries.append({"key": _key("step", system, _visible_text(messages), names, model), "kind": "step",
                             "content": [_block(b) for b in turn.content], "stop_reason": turn.stop_reason})
        return turn

    def save(self, path: Path, known_values: list[str], model: str) -> dict:
        body = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in self.entries)
        leaks = contains_pii(body, known_values)
        if leaks:
            raise ValueError(f"cassette not written: raw PII detected {sorted(set(leaks))}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        meta = {"recorded": datetime.now(timezone.utc).isoformat(timespec="minutes"), "model": model,
                "backend": self.inner.name, "answers": len(self.entries)}
        path.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2) + "\n")
        return meta


class ReplayBackend:
    """Serves recorded answers; falls back to the offline stand-in, and counts, on a miss."""
    name = "replay"

    def __init__(self, cassette: Path):
        self.entries = {}
        for line in cassette.read_text().splitlines():
            if line.strip():
                e = json.loads(line)
                self.entries.setdefault(e["key"], e)
        meta = cassette.with_suffix(".meta.json")
        self.meta = json.loads(meta.read_text()) if meta.exists() else {}
        self.hits = self.misses = 0
        self._offline = OfflineBackend()

    def complete(self, system: str, user: str, schema: type[T], model: str) -> T:
        e = self.entries.get(_key("complete", system, user, schema.__name__, model))
        if e is None:
            self.misses += 1
            return self._offline.complete(system, user, schema, model)
        self.hits += 1
        return schema.model_validate(e["output"])

    def step(self, system: str, messages: list[dict], tools: list[dict], model: str) -> Turn:
        names = ",".join(sorted(t["name"] for t in tools))
        e = self.entries.get(_key("step", system, _visible_text(messages), names, model))
        if e is None:
            self.misses += 1
            return self._offline.step(system, messages, tools, model)
        self.hits += 1
        from .llm import from_api_name
        content = e["content"]
        calls = [ToolCall(b["id"], from_api_name(b["name"]), dict(b.get("input") or {}))
                 for b in content if b.get("type") == "tool_use"]
        text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
        return Turn(content=content, calls=calls, text=text, stop_reason=e["stop_reason"])


CASSETTE = Path(__file__).resolve().parents[2] / "data" / "recorded" / "monday.jsonl"


def demo_backend():
    """What the demo page uses: the recorded Claude run if there is one, else the offline stand-in."""
    return ReplayBackend(CASSETTE) if CASSETTE.exists() else OfflineBackend()
