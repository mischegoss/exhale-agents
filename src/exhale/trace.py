"""Lightweight tracing for multi-agent runs. Every span is PII-checked like the audit log,
so a trace is safe to show on a page or in a slide."""

from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Iterator

from .skills.pii_redact import contains_pii


class PIIInTrace(ValueError):
    pass


@dataclass
class Span:
    name: str
    actor: str
    span_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    parent_id: str | None = None
    attrs: dict = field(default_factory=dict)
    start_ms: float = 0.0
    duration_ms: float = 0.0


class Tracer:
    def __init__(self, known_values: list[str] | None = None):
        self.trace_id = "tr-" + uuid.uuid4().hex[:10]
        self.spans: list[Span] = []
        self._stack: list[Span] = []
        self._t0 = time.perf_counter()
        self._known = known_values or []

    @contextmanager
    def span(self, name: str, actor: str, **attrs) -> Iterator[Span]:
        s = Span(name=name, actor=actor, attrs=dict(attrs),
                 parent_id=self._stack[-1].span_id if self._stack else None,
                 start_ms=round((time.perf_counter() - self._t0) * 1000, 2))
        self.spans.append(s)
        self._stack.append(s)
        try:
            yield s
        finally:
            self._stack.pop()
            s.duration_ms = round((time.perf_counter() - self._t0) * 1000 - s.start_ms, 2)
            leaks = contains_pii(json.dumps(s.attrs), self._known)
            if leaks:
                raise PIIInTrace(f"span '{name}' carries raw PII: {sorted(set(leaks))}")

    def to_dict(self) -> dict:
        return {"trace_id": self.trace_id, "spans": [asdict(s) for s in self.spans]}

    def tree(self) -> str:
        children: dict[str | None, list[Span]] = {}
        for s in self.spans:
            children.setdefault(s.parent_id, []).append(s)
        lines: list[str] = [f"trace {self.trace_id}"]

        def walk(parent: str | None, prefix: str) -> None:
            kids = children.get(parent, [])
            for i, s in enumerate(kids):
                last = i == len(kids) - 1
                extra = ", ".join(f"{k}={v}" for k, v in s.attrs.items() if k != "text")
                lines.append(f"{prefix}{'└─' if last else '├─'} {s.actor}: {s.name}" + (f" ({extra})" if extra else ""))
                walk(s.span_id, prefix + ("   " if last else "│  "))
        walk(None, "")
        return "\n".join(lines)

    def mermaid(self) -> str:
        """A sequence diagram of the handoffs, for READMEs and slides."""
        def pid(a: str) -> str:
            return a.replace(" ", "_").replace("-", "_")

        order = ["Caregiver", "Supervisor", "pii-redact", "safety-screen", "Offload", "Admin", "Support", "Approval queue"]
        used = {s.actor for s in self.spans} | {"Caregiver"}
        if any(s.attrs.get("gate") for s in self.spans):
            used.add("Approval queue")
        out = ["sequenceDiagram"] + [f"    participant {pid(a)} as {a}" for a in order if a in used]
        by_id = {s.span_id: s for s in self.spans}
        for s in self.spans:
            parent = by_id[s.parent_id].actor if s.parent_id else "Caregiver"
            src, dst = pid(parent), pid(s.actor)
            label = s.name + (f": {s.attrs['result']}" if "result" in s.attrs else "")
            if src != dst:
                out.append(f"    {src}->>{dst}: {label}")
            else:
                out.append(f"    Note over {dst}: {label}")
            if s.attrs.get("gate"):
                out.append(f"    {dst}-->>Approval_queue: {s.attrs['gate']} ({s.attrs.get('approver', '')})")
        return "\n".join(out)
