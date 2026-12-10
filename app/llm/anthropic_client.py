"""Anthropic Messages API over httpx."""

from __future__ import annotations

from typing import Any

import httpx

from app.llm.base import ToolCallRequest
from app.llm.http_client import HttpLLMClient, ProviderReply
from app.llm.settings import LLMSettings

API_VERSION = "2026-10-21"
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_REFUSAL_FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-1",
        "claude-fable-5-2",
        "claude-opus-5",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
    }
)


class AnthropicClient(HttpLLMClient):
    """Sends no sampling or thinking parameters: current models reject them."""

    provider = "anthropic"
    url = "https://api.anthropic.com/v1/messages"

    def __init__(
        self, settings: LLMSettings, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        super().__init__(
            settings,
            api_key=settings.anthropic_api_key,
            model=settings.anthropic_model,
            fallback_model=settings.anthropic_fallback_model,
            transport=transport,
        )

    def _build_request(
        self, model: str, prompt: str, declarations: list[dict], max_tokens: int
    ) -> tuple[dict[str, str], dict[str, Any]]:
        headers = {
            "x-api-key": self._api_key.get_secret_value(),
            "anthropic-version": API_VERSION,
        }
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if self._settings.anthropic_refusal_fallback and model in _REFUSAL_FALLBACK_MODELS:
            headers["anthropic-beta"] = _FALLBACK_BETA
            body["fallbacks"] = "default"
        if declarations:
            body["tools"] = [
                {
                    "name": item["name"],
                    "description": item.get("description", ""),
                    "input_schema": item["parameters"],
                }
                for item in declarations
            ]
            # Forced tool use is rejected by current models; the contract carries one call.
            body["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}
        return headers, body

    def _read_reply(self, data: dict[str, Any]) -> ProviderReply:
        blocks = data["content"]
        stop_reason = data["stop_reason"]
        blocked = stop_reason == "refusal"
        tool_call = None
        for block in blocks:
            if block["type"] == "tool_use" and not blocked:
                if not isinstance(block["input"], dict):
                    raise ValueError("tool input is not an object")
                tool_call = ToolCallRequest(block["name"], block["input"])
                break
        usage = data.get("usage") or {}
        input_tokens = usage.get("input_tokens")
        output_tokens = usage.get("output_tokens")
        known = [value for value in (input_tokens, output_tokens) if value is not None]
        return ProviderReply(
            text="".join(block["text"] for block in blocks if block["type"] == "text"),
            model=data.get("model"),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=sum(known) if known else None,
            finish_reason=stop_reason,
            truncated=stop_reason in {"max_tokens", "model_context_window_exceeded"},
            blocked=blocked,
            tool_call=tool_call,
        )
