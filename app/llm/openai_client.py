"""OpenAI Chat Completions over httpx."""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.llm.base import ToolCallRequest
from app.llm.http_client import HttpLLMClient, ProviderReply
from app.llm.settings import LLMSettings


class OpenAIClient(HttpLLMClient):
    provider = "openai"
    url = "https://api.openai.com/v1/chat/completions"

    def __init__(
        self, settings: LLMSettings, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        super().__init__(
            settings,
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            fallback_model=settings.openai_fallback_model,
            transport=transport,
        )

    def _build_request(
        self, model: str, prompt: str, declarations: list[dict], max_tokens: int
    ) -> tuple[dict[str, str], dict[str, Any]]:
        headers = {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_completion_tokens": max_tokens,
        }
        if declarations:
            body["tools"] = [{"type": "function", "function": item} for item in declarations]
            body["parallel_tool_calls"] = False  # the contract carries one call
        return headers, body

    def _read_reply(self, data: dict[str, Any]) -> ProviderReply:
        choice = data["choices"][0]
        message = choice["message"]
        finish_reason = choice.get("finish_reason")
        truncated = finish_reason == "length"
        blocked = finish_reason == "content_filter" or bool(message.get("refusal"))
        tool_call = None
        calls = message.get("tool_calls")
        if calls and not blocked:
            function = calls[0]["function"]
            # A truncated call has unreliable JSON; it is rejected upstream anyway.
            arguments = {} if truncated else json.loads(function["arguments"] or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("tool arguments are not an object")
            tool_call = ToolCallRequest(function["name"], arguments)
        usage = data.get("usage") or {}
        return ProviderReply(
            text=message.get("content") or "",
            model=data.get("model"),
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            total_tokens=usage.get("total_tokens"),
            finish_reason=finish_reason,
            truncated=truncated,
            blocked=blocked,
            tool_call=tool_call,
        )
