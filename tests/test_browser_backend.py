"""Claude with the visitor's own key, from the browser. The HTTP layer is faked here."""

import json

import pytest

from exhale import playground
from exhale.agents import offload
from exhale.browser_backend import BackendError, BrowserClaudeBackend, strict_schema
from exhale.runtime import Runtime
from exhale.schemas import OffloadPlan, SupportDraft

KEY = "sk-ant-test-0123456789abcdef"


class FakeAPI:
    """Answers like the Messages API: a tool call on the first turn, then a closing line."""

    def __init__(self, status=200, error=None):
        self.requests, self.status, self.error = [], status, error

    def __call__(self, url, headers, body):
        req = json.loads(body)
        self.requests.append({"url": url, "headers": headers, "body": req})
        if self.status != 200:
            return self.status, json.dumps({"type": "error", "error": self.error})
        if "output_config" in req and "format" in req["output_config"]:
            return 200, json.dumps({"stop_reason": "end_turn", "content": [
                {"type": "text", "text": json.dumps({"category": "how_to", "reply": "Open Settings."})}]})
        turns = sum(1 for m in req["messages"] if m["role"] == "assistant")
        if turns == 0:
            return 200, json.dumps({"stop_reason": "tool_use", "content": [
                {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJl"},
                {"type": "tool_use", "id": "toolu_1", "name": "reminders__create",
                 "input": {"text": "Call [PHARMACY_1]", "when": "Tuesday"}}]})
        return 200, json.dumps({"stop_reason": "end_turn", "content": [{"type": "text", "text": "Done. Rest now."}]})


@pytest.fixture
def api():
    return FakeAPI()


@pytest.fixture
def live_rt(tmp_path, api):
    return Runtime(backend=BrowserClaudeBackend(KEY, transport=api), audit_path=tmp_path / "audit.jsonl")


def test_request_shape(live_rt, api):
    res = offload.run("Remind me Tuesday to call Lakeview Pharmacy.", live_rt)
    assert res.status == "done" and [s["tool"] for s in res.steps] == ["reminders.create"]
    first = api.requests[0]
    assert first["url"] == "https://api.anthropic.com/v1/messages"
    assert first["headers"]["anthropic-dangerous-direct-browser-access"] == "true"
    assert first["headers"]["x-api-key"] == KEY
    assert all("." not in t["name"] for t in first["body"]["tools"])
    assert first["body"]["thinking"] == {"type": "adaptive"}
    # the thinking block goes back unchanged on the next turn
    assert api.requests[1]["body"]["messages"][1]["content"][0]["type"] == "thinking"
    # and no raw value ever reached the API
    assert "Lakeview" not in json.dumps([r["body"] for r in api.requests])


def test_key_never_reaches_the_log_or_the_page(live_rt, api, tmp_path):
    offload.run("Remind me Tuesday to call Lakeview Pharmacy.", live_rt)
    assert KEY not in (tmp_path / "audit.jsonl").read_text()
    assert KEY not in repr(live_rt.backend)


def test_structured_output_for_single_call_agents(live_rt):
    out = live_rt.backend.complete("sys", "How do I export?", SupportDraft, "claude-opus-5-5")
    assert out.category == "how_to"


def test_strict_schema_closes_every_object():
    s = strict_schema(OffloadPlan.model_json_schema())
    def objects(x):
        if isinstance(x, dict):
            if x.get("type") == "object":
                yield x
            for v in x.values():
                yield from objects(v)
        elif isinstance(x, list):
            for v in x:
                yield from objects(v)
    objs = list(objects(s))
    assert objs and all(o["additionalProperties"] is False for o in objs)


def test_api_errors_are_readable_and_never_echo_the_key(tmp_path):
    api = FakeAPI(401, {"type": "authentication_error", "message": f"invalid x-api-key {KEY}"})
    be = BrowserClaudeBackend(KEY, transport=api)
    with pytest.raises(BackendError) as e:
        be.complete("sys", "hi", SupportDraft, "claude-opus-5-5")
    assert "authentication_error" in str(e.value) and KEY not in str(e.value)


def test_playground_switches_backend_and_forgets_the_key(api):
    out = playground.configure({"backend": "claude", "api_key": KEY}, transport=api)
    assert out["backend"] == "claude" and KEY not in json.dumps(out)
    run = json.loads(playground.handle(json.dumps({"op": "run", "text": "Remind me Tuesday to call Lakeview Pharmacy."})))
    assert KEY not in json.dumps(run) and run["backend"] == "claude"
    back = playground.configure({"backend": "offline"})
    assert back["backend"] == "offline"


def test_empty_key_is_refused():
    assert "no API key" in playground.configure({"backend": "claude", "api_key": " "}, transport=FakeAPI())["error"]


def test_local_server_does_not_take_keys():
    assert "EXHALE_BACKEND" in playground.configure({"backend": "claude", "api_key": KEY})["error"]
