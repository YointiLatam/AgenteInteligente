import json
from types import SimpleNamespace

import pytest

from app.integrations.gemini import GeminiClient, GeminiGenerationError, ToolCallRequest
from app.integrations.settings import IntegrationsSettings
from app.tools.registry import build_default_registry


def _client(response):
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        return response

    settings = IntegrationsSettings(_env_file=None, gemini_api_key="k")
    return GeminiClient(settings, completion_fn=completion), calls


def _response(content=None, tool_calls=None, finish_reason="stop"):
    message = {"content": content, "tool_calls": tool_calls}
    return {"model": "m", "choices": [{"message": message, "finish_reason": finish_reason}]}


def _call(name, arguments):
    return SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))


def test_generate_with_tools_returns_the_requested_call():
    call = _call("get_order_status", json.dumps({"order_number": "ORD-1001"}))
    client, calls = _client(_response(tool_calls=[call], finish_reason="tool_calls"))
    declarations = build_default_registry().declarations()

    result = client.generate_with_tools("hola", declarations)

    assert result.tool_call == ToolCallRequest("get_order_status", {"order_number": "ORD-1001"})
    assert result.raw_payload["provider"] == "gemini"
    assert [t["function"] for t in calls[0]["tools"]] == declarations


def test_generate_with_tools_returns_text_when_no_tool_is_needed():
    client, _ = _client(_response(content="Hola"))

    result = client.generate_with_tools("hola", build_default_registry().declarations())

    assert (result.text, result.tool_call) == ("Hola", None)


@pytest.mark.parametrize(
    "response",
    [
        _response(content=""),
        _response(tool_calls=[_call("get_order_status", "{not json")]),
        _response(tool_calls=[_call("get_order_status", "{}")], finish_reason="length"),
        _response(content="Hola", finish_reason="content_filter"),
    ],
)
def test_generate_with_tools_without_usable_output_raises(response):
    client, _ = _client(response)

    with pytest.raises(GeminiGenerationError):
        client.generate_with_tools("hola", build_default_registry().declarations())
