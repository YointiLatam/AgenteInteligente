from types import SimpleNamespace

import pytest

from app.integrations.gemini import GeminiClient, GeminiGenerationError
from app.integrations.settings import IntegrationsSettings
from app.llm.base import ToolCallRequest
from app.tools.registry import build_default_registry


def _client(response):
    client = GeminiClient(IntegrationsSettings(_env_file=None, gemini_api_key="k"))
    calls = []

    def generate_content(**kwargs):
        calls.append(kwargs)
        return response

    client._client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    return client, calls


def _response(text=None, function_calls=None):
    return SimpleNamespace(
        text=text,
        function_calls=function_calls,
        usage_metadata=None,
        model_version="m",
        candidates=[],
        prompt_feedback=None,
    )


def test_generate_with_tools_returns_the_requested_call():
    call = SimpleNamespace(name="get_order_status", args={"order_number": "ORD-1001"})
    client, calls = _client(_response(function_calls=[call]))
    declarations = build_default_registry().declarations()

    result = client.generate_with_tools("hola", declarations)

    assert result.tool_call == ToolCallRequest("get_order_status", {"order_number": "ORD-1001"})
    assert result.raw_payload["provider"] == "gemini"
    sent = calls[0]["config"].tools[0].function_declarations
    assert [d.name for d in sent] == [d["name"] for d in declarations]


def test_generate_with_tools_returns_text_when_no_tool_is_needed():
    client, _ = _client(_response(text="Hola"))

    result = client.generate_with_tools("hola", build_default_registry().declarations())

    assert (result.text, result.tool_call) == ("Hola", None)


def test_generate_with_tools_without_usable_output_raises():
    client, _ = _client(_response(text=""))

    with pytest.raises(GeminiGenerationError):
        client.generate_with_tools("hola", build_default_registry().declarations())
