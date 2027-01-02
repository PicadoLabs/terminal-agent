"""Gemini tool history keeps thought signatures and groups parallel calls."""

import httpx

from terminal_agent.providers.base import LLMMessage, LLMToolCall
from terminal_agent.providers.gemini_provider import SKIP_SIGNATURE, GeminiProvider


def _send(monkeypatch, messages, reply_parts):
    """Run one request against a faked API; return (payload, response)."""
    sent = {}

    def post(self, url, json=None, **kwargs):
        sent.update(json)
        body = {"candidates": [{"content": {"parts": reply_parts}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.Client, "post", post)
    response = GeminiProvider(api_key="test").generate(messages)
    return sent, response


def _exchange(call):
    """History entries in the shape the agent loop records them."""
    return [
        LLMMessage(role="assistant", tool_calls=[call]),
        LLMMessage(role="tool", name=call.name, tool_call_id=call.id, content="ok"),
    ]


def _shape(payload):
    return [(c["role"], [next(k for k in p if k != "thoughtSignature") for p in c["parts"]])
            for c in payload["contents"]]


USER = LLMMessage(role="user", content="go")


def test_parallel_calls_round_trip(monkeypatch):
    reply = [
        {"functionCall": {"id": "a1", "name": "read", "args": {}}, "thoughtSignature": "sig-A"},
        {"functionCall": {"id": "b2", "name": "list", "args": {}}},
    ]
    _, response = _send(monkeypatch, [USER], reply)
    history = [USER]
    for call in response.tool_calls:
        history += _exchange(call)

    payload, _ = _send(monkeypatch, history, [{"text": "done"}])

    assert _shape(payload) == [
        ("user", ["text"]),
        ("model", ["functionCall", "functionCall"]),
        ("user", ["functionResponse", "functionResponse"]),
    ]
    calls = payload["contents"][1]["parts"]
    assert calls[0]["thoughtSignature"] == "sig-A"
    assert "thoughtSignature" not in calls[1]
    assert [p["functionResponse"]["id"] for p in payload["contents"][2]["parts"]] == ["a1", "b2"]


def test_sequential_calls_stay_separate_and_keep_signatures(monkeypatch):
    history = [USER]
    history += _exchange(LLMToolCall(id="a1", name="read", thought_signature="sig-A", turn_id="1"))
    history += _exchange(LLMToolCall(id="b2", name="list", thought_signature="sig-B", turn_id="2"))

    payload, _ = _send(monkeypatch, history, [{"text": "done"}])

    assert [role for role, _ in _shape(payload)] == ["user", "model", "user", "model", "user"]
    assert payload["contents"][1]["parts"][0]["thoughtSignature"] == "sig-A"
    assert payload["contents"][3]["parts"][0]["thoughtSignature"] == "sig-B"


def test_replayed_step_without_signature_uses_skip_value(monkeypatch):
    history = [USER] + _exchange(LLMToolCall(id="call_1", name="read"))

    payload, _ = _send(monkeypatch, history, [{"text": "done"}])

    part = payload["contents"][1]["parts"][0]
    assert part["thoughtSignature"] == SKIP_SIGNATURE
    assert "id" not in part["functionCall"]
