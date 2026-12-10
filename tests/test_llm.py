import json

import httpx
import pytest

from app.integrations.gemini import GeminiClient, GeminiGenerationError, GeminiNotConfigured
from app.llm import factory
from app.llm.anthropic_client import AnthropicClient
from app.llm.base import ToolCallRequest
from app.llm.factory import build_llm_client
from app.llm.openai_client import OpenAIClient
from app.llm.settings import LLMSettings

KEY = "test-key-never-logged"
DECLARATIONS = [
    {
        "name": "lookup_order",
        "description": "Busca un pedido",
        "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}},
    }
]
METRIC_KEYS = {"provider", "model", "input_tokens", "output_tokens", "total_tokens", "latency_ms"}


def settings(**values) -> LLMSettings:
    base = {"openai_api_key": KEY, "anthropic_api_key": KEY}
    return LLMSettings(_env_file=None, **{**base, **values})


def openai_body(text="hola", finish="stop", tool=None) -> dict:
    message = {"role": "assistant", "content": text}
    if tool:
        message["tool_calls"] = [
            {"id": "c1", "type": "function", "function": {"name": tool[0], "arguments": tool[1]}}
        ]
    return {
        "model": "served-openai",
        "choices": [{"message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
    }


def anthropic_body(text="hola", stop="end_turn", tool=None) -> dict:
    content = [{"type": "thinking", "thinking": "", "signature": "s"}]
    content.append({"type": "text", "text": text})
    if tool:
        content.append({"type": "tool_use", "id": "t1", "name": tool[0], "input": tool[1]})
    return {
        "model": "served-anthropic",
        "content": content,
        "stop_reason": stop,
        "usage": {"input_tokens": 7, "output_tokens": 3},
    }


class Server:
    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, int):
            return httpx.Response(response, json={"error": {"message": "boom"}})
        return httpx.Response(200, json=response)

    def sent(self, index=0) -> dict:
        return json.loads(self.requests[index].content)


PROVIDERS = [
    ("openai", OpenAIClient, openai_body),
    ("anthropic", AnthropicClient, anthropic_body),
]


@pytest.mark.parametrize(("provider", "client_class", "body"), PROVIDERS)
def test_generate_returns_text_and_metrics(provider, client_class, body):
    server = Server(body())
    result = client_class(settings(), transport=server.transport).generate("hola")

    assert result.text == "hola"
    assert METRIC_KEYS <= result.raw_payload.keys()
    assert result.raw_payload["provider"] == provider
    assert result.raw_payload["model"] == f"served-{provider}"
    assert result.raw_payload["total_tokens"] == 10
    assert KEY not in json.dumps(result.raw_payload)


def test_openai_request_shape():
    server = Server(openai_body())
    OpenAIClient(settings(openai_model="m1"), transport=server.transport).generate("hola")

    request = server.requests[0]
    assert str(request.url) == "https://api.openai.com/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert server.sent()["model"] == "m1"
    assert server.sent()["messages"] == [{"role": "user", "content": "hola"}]


def test_anthropic_request_shape_has_no_removed_parameters():
    server = Server(anthropic_body())
    AnthropicClient(settings(), transport=server.transport).generate("hola")

    request = server.requests[0]
    sent = server.sent()
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == KEY
    assert request.headers["anthropic-version"] == "2026-10-21"
    assert request.headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
    assert sent["fallbacks"] == "default"
    assert sent["max_tokens"] > 0
    assert not {"temperature", "top_p", "top_k", "thinking"} & sent.keys()


def test_anthropic_omits_refusal_fallback_for_unlisted_models():
    server = Server(anthropic_body())
    configured = settings(anthropic_model="claude-haiku-4-5")
    AnthropicClient(configured, transport=server.transport).generate("hola")

    assert "fallbacks" not in server.sent()
    assert "anthropic-beta" not in server.requests[0].headers


@pytest.mark.parametrize(("provider", "client_class", "body"), PROVIDERS)
def test_generate_with_tools_returns_the_tool_call(provider, client_class, body):
    arguments = {"order_id": "A1"}
    encoded = json.dumps(arguments) if provider == "openai" else arguments
    finish = "tool_calls" if provider == "openai" else "tool_use"
    server = Server(body("", finish, tool=("lookup_order", encoded)))

    result = client_class(settings(), transport=server.transport).generate_with_tools(
        "mi pedido", DECLARATIONS
    )

    assert result.tool_call == ToolCallRequest("lookup_order", arguments)
    tool = server.sent()["tools"][0]
    declared = tool["function"] if provider == "openai" else tool
    assert declared["name"] == "lookup_order"
    schema = declared["parameters" if provider == "openai" else "input_schema"]
    assert schema == DECLARATIONS[0]["parameters"]


@pytest.mark.parametrize(("provider", "client_class", "body"), PROVIDERS)
def test_generate_with_tools_without_call_or_declarations(provider, client_class, body):
    server = Server(body())

    result = client_class(settings(), transport=server.transport).generate_with_tools("hola", [])

    assert result.text == "hola"
    assert result.tool_call is None
    assert "tools" not in server.sent()


@pytest.mark.parametrize(
    ("client_class", "response"),
    [
        (OpenAIClient, openai_body("", "tool_calls", tool=("lookup_order", "{not json"))),
        (OpenAIClient, openai_body("", "tool_calls", tool=("lookup_order", "[1]"))),
        (OpenAIClient, openai_body("", "tool_calls", tool=("delete_all", "{}"))),
        (OpenAIClient, openai_body("", "length", tool=("lookup_order", "{}"))),
        (AnthropicClient, anthropic_body("", "max_tokens", tool=("lookup_order", {}))),
        (AnthropicClient, anthropic_body("", "refusal")),
        (AnthropicClient, anthropic_body("", "tool_use", tool=("delete_all", {}))),
        (OpenAIClient, openai_body("", "content_filter")),
        (OpenAIClient, {"unexpected": True}),
        (AnthropicClient, {"unexpected": True}),
    ],
)
def test_unusable_tool_responses_fail_closed(client_class, response):
    server = Server(response)

    with pytest.raises(GeminiGenerationError):
        client_class(settings(), transport=server.transport).generate_with_tools("x", DECLARATIONS)


@pytest.mark.parametrize(("provider", "client_class", "body"), PROVIDERS)
def test_http_errors_become_safe_generation_errors(provider, client_class, body, caplog):
    server = Server(401)

    with pytest.raises(GeminiGenerationError) as caught:
        client_class(settings(), transport=server.transport).generate("hola")

    assert caught.value.raw_payload["provider"] == provider
    assert KEY not in json.dumps(caught.value.raw_payload) + str(caught.value) + caplog.text
    assert caught.value.__cause__ is None


def fallback(client, **overrides):
    arguments = {"fallback_eligible": True, "estimated_input_tokens": 10, **overrides}
    return client.generate_with_fallback("hola", **arguments)


@pytest.mark.parametrize(("provider", "client_class", "body"), PROVIDERS)
@pytest.mark.parametrize("failure", [503, httpx.ReadTimeout("slow")])
def test_fallback_after_recoverable_error(provider, client_class, body, failure):
    server = Server(failure, body("segundo"))
    configured = settings(llm_fallback_enabled=True, **{f"{provider}_fallback_model": "backup"})

    result = fallback(client_class(configured, transport=server.transport))

    assert result.text == "segundo"
    assert result.raw_payload["fallback_used"] is True
    assert result.raw_payload["attempt_count"] == 2
    assert server.sent(1)["model"] == "backup"


@pytest.mark.parametrize(
    ("enabled", "response", "overrides"),
    [
        (False, 503, {}),
        (True, 401, {}),
        (True, 503, {"fallback_eligible": False}),
        (True, 503, {"fallback_attempted": True}),
        (True, 503, {"estimated_input_tokens": 1_000_000}),
        (True, openai_body("", "content_filter"), {}),
    ],
)
def test_fallback_is_not_attempted(enabled, response, overrides):
    server = Server(response)
    client = OpenAIClient(settings(llm_fallback_enabled=enabled), transport=server.transport)

    with pytest.raises(GeminiGenerationError) as caught:
        fallback(client, **overrides)

    assert len(server.requests) == 1
    assert caught.value.raw_payload["attempt_count"] == 1


def test_fallback_on_truncated_primary_and_primary_success():
    server = Server(openai_body("cort", "length"), openai_body("completo"), openai_body("ok"))
    client = OpenAIClient(settings(llm_fallback_enabled=True), transport=server.transport)

    assert fallback(client).raw_payload["fallback_reason"] == "truncated_response"
    assert fallback(client).raw_payload["fallback_used"] is False


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
@pytest.mark.parametrize("key", [None, "", "   "])
def test_missing_key_raises_gemini_compatible_error(provider, key):
    configured = settings(llm_provider=provider, **{f"{provider}_api_key": key})

    with pytest.raises(GeminiNotConfigured):
        build_llm_client(configured)


def test_factory_selects_the_provider():
    assert isinstance(build_llm_client(settings(llm_provider="OpenAI")), OpenAIClient)
    assert isinstance(build_llm_client(settings(llm_provider="anthropic")), AnthropicClient)
    with pytest.raises(GeminiNotConfigured):
        build_llm_client(settings(llm_provider="otro"))


def test_factory_defaults_to_the_existing_gemini_client(monkeypatch):
    from app.integrations.settings import IntegrationsSettings

    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setattr(
        factory,
        "get_integrations_settings",
        lambda: IntegrationsSettings(_env_file=None, gemini_api_key="fake"),
    )

    assert isinstance(build_llm_client(LLMSettings(_env_file=None)), GeminiClient)


def test_settings_read_env_and_hide_keys(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_MODEL", "from-env")

    configured = LLMSettings(_env_file=None)

    assert configured.anthropic_model == "from-env"
    assert KEY not in repr(configured)
