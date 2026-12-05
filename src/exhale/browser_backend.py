"""Claude from the visitor's browser, with the visitor's own API key.

The hosted playground has no server, so there is nowhere safe to keep a key. Instead the visitor
pastes their own. It lives only in the page's memory: it is sent to api.anthropic.com and nowhere
else, it is never written to the audit log, a trace or the page, and closing the tab forgets it.

This backend speaks the Messages API over plain HTTP because the Anthropic SDK does not run in
Pyodide. The HTTP call itself is a synchronous XMLHttpRequest made from a Web Worker (sync XHR is
fine off the main thread), so the agents' code stays exactly the same as on the server. Tests
swap in a fake transport.

Everything else is unchanged: the model gateway still refuses any prompt with raw PII before this
backend sees it, and the policy guard still checks every tool call the model makes.
"""

from __future__ import annotations

import copy
import json
from typing import Callable, TypeVar

from pydantic import BaseModel

from .llm import ModelRefused, from_api_name, to_api_name
from .loop import ToolCall, Turn

T = TypeVar("T", bound=BaseModel)
API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"

Transport = Callable[[str, dict, str], tuple[int, str]]   # (url, headers, body) -> (status, text)


class BackendError(RuntimeError):
    """The API call failed (bad key, rate limit, network). The message never contains the key."""


def xhr_transport(url: str, headers: dict, body: str) -> tuple[int, str]:  # pragma: no cover - Pyodide only
    from js import XMLHttpRequest  # type: ignore[import-not-found]

    xhr = XMLHttpRequest.new()
    xhr.open("POST", url, False)          # synchronous: we are inside a Web Worker
    for k, v in headers.items():
        xhr.setRequestHeader(k, v)
    try:
        xhr.send(body)
    except Exception as e:  # network error, CORS, offline
        raise BackendError(f"could not reach the Claude API ({type(e).__name__})") from None
    return int(xhr.status), str(xhr.responseText)


_UNSUPPORTED = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                "minLength", "maxLength", "minItems", "maxItems", "pattern", "title"}


def strict_schema(schema: dict) -> dict:
    """A pydantic JSON schema, made acceptable to structured outputs:
    every object closed with additionalProperties: false, unsupported constraints removed."""
    s = copy.deepcopy(schema)

    def walk(x):
        if isinstance(x, dict):
            for k in list(x):
                if k in _UNSUPPORTED and not isinstance(x.get(k), dict):
                    del x[k]
            if x.get("type") == "object" or "properties" in x:
                x["additionalProperties"] = False
            for k, v in x.items():
                if k != "properties":
                    walk(v)
                else:
                    for prop in v.values():
                        walk(prop)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(s)
    return s


class BrowserClaudeBackend:
    name = "claude"

    def __init__(self, api_key: str, transport: Transport | None = None, effort: str = "medium"):
        if not api_key or not api_key.strip():
            raise BackendError("no API key given")
        self._key = api_key.strip()
        self._transport = transport or xhr_transport
        self.effort = effort
        self.calls = 0

    def __repr__(self) -> str:  # never show the key, even in a traceback
        return "BrowserClaudeBackend(key=***)"

    def _post(self, body: dict) -> dict:
        headers = {
            "content-type": "application/json",
            "x-api-key": self._key,
            "anthropic-version": API_VERSION,
            # Required for any call made from a browser. Safe here: the key is the visitor's own.
            "anthropic-dangerous-direct-browser-access": "true",
        }
        status, text = self._transport(API_URL, headers, json.dumps(body))
        self.calls += 1
        try:
            data = json.loads(text) if text else {}
        except json.JSONDecodeError:
            data = {}
        if status != 200:
            err = (data.get("error") or {}) if isinstance(data, dict) else {}
            msg = err.get("message") or f"HTTP {status}"
            raise BackendError(f"Claude API error ({err.get('type', status)}): {msg}".replace(self._key, "***"))
        return data

    def complete(self, system: str, user: str, schema: type[T], model: str) -> T:
        data = self._post({
            "model": model, "max_tokens": 16000, "system": system,
            "messages": [{"role": "user", "content": user}],
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.effort,
                              "format": {"type": "json_schema", "schema": strict_schema(schema.model_json_schema())}},
        })
        if data.get("stop_reason") == "refusal":
            raise ModelRefused("model returned stop_reason=refusal")
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        try:
            return schema.model_validate_json(text)
        except ValueError as e:
            raise ModelRefused(f"model output did not match {schema.__name__}: {str(e)[:120]}") from None

    def step(self, system: str, messages: list[dict], tools: list[dict], model: str) -> Turn:
        data = self._post({
            "model": model, "max_tokens": 16000, "system": system, "messages": messages,
            "tools": [{**t, "name": to_api_name(t["name"])} for t in tools],
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.effort},
        })
        if data.get("stop_reason") == "refusal":
            raise ModelRefused("model returned stop_reason=refusal")
        content = data.get("content", [])
        calls = [ToolCall(b["id"], from_api_name(b["name"]), dict(b.get("input") or {}))
                 for b in content if b.get("type") == "tool_use"]
        text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
        # content goes back unchanged on the next turn, thinking blocks included
        return Turn(content=content, calls=calls, text=text, stop_reason=data.get("stop_reason", ""))
