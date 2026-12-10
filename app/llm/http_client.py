"""Shared behaviour of the providers reached over plain HTTP (see ``app.llm.base``).

Subclasses only describe the request and read the response. Errors never carry the response
body or the request headers, so a credential cannot reach logs through an exception.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from time import perf_counter
from typing import Any, ClassVar

import httpx
from pydantic import SecretStr

from app.integrations.gemini import GeminiResult
from app.llm.base import LLMToolResult, ToolCallRequest
from app.llm.errors import LLMGenerationError, LLMNotConfigured
from app.llm.settings import LLMSettings

_RECOVERABLE_STATUS = frozenset({408, 500, 502, 503, 504, 529})
_TOKEN_FIELDS = ("input_tokens", "output_tokens", "total_tokens", "latency_ms")


@dataclass(frozen=True)
class ProviderReply:
    """A provider response reduced to what the contract needs."""

    text: str
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    finish_reason: str | None
    truncated: bool = False
    blocked: bool = False
    tool_call: ToolCallRequest | None = None


class HttpLLMClient(ABC):
    provider: ClassVar[str]
    url: ClassVar[str]

    def __init__(
        self,
        settings: LLMSettings,
        *,
        api_key: SecretStr | None,
        model: str,
        fallback_model: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if api_key is None or not api_key.get_secret_value().strip():
            raise LLMNotConfigured(f"Missing credential for provider '{self.provider}'")
        self._api_key = api_key
        self._settings = settings
        self._model = model
        self._fallback_model = fallback_model
        self._transport = transport

    @abstractmethod
    def _build_request(
        self, model: str, prompt: str, declarations: list[dict], max_tokens: int
    ) -> tuple[dict[str, str], dict[str, Any]]:
        """Return ``(headers, json_body)``."""

    @abstractmethod
    def _read_reply(self, data: dict[str, Any]) -> ProviderReply:
        """Read a 2xx body; may raise KeyError, TypeError, IndexError or ValueError."""

    def generate(self, prompt: str) -> GeminiResult:
        reply, payload = self._single_attempt(prompt)
        if reply.blocked:
            raise LLMGenerationError({**payload, "error": "safety_blocked"})
        return GeminiResult(text=reply.text, raw_payload=payload)

    def generate_with_tools(self, prompt: str, declarations: list[dict]) -> LLMToolResult:
        reply, payload = self._single_attempt(prompt, declarations)
        call = reply.tool_call
        declared = {declaration["name"] for declaration in declarations}
        # Fail closed: never hand over a call that is partial, refused or was not declared.
        if reply.blocked:
            problem = "safety_blocked"
        elif call is not None and reply.truncated:
            problem = "truncated_tool_call"
        elif call is not None and call.name not in declared:
            problem = "undeclared_tool"
        elif call is None and not reply.text.strip():
            problem = "empty_response"
        else:
            return LLMToolResult(text=reply.text, raw_payload=payload, tool_call=call)
        raise LLMGenerationError({**payload, "error": problem})

    def generate_with_fallback(
        self,
        prompt: str,
        *,
        fallback_eligible: bool,
        estimated_input_tokens: int,
        fallback_attempted: bool = False,
    ) -> GeminiResult:
        """Same policy as the Gemini client: at most one retry on the fallback model."""
        attempts: list[dict[str, Any]] = []
        try:
            reply, payload = self._call(self._model, prompt)
        except LLMGenerationError as error:
            attempts.append({**error.raw_payload, "outcome": "error"})
            if not error.raw_payload.get("recoverable"):
                raise self._failure(attempts, "primary_error_nonrecoverable") from None
            reason = "primary_error_recoverable"
        else:
            if reply.blocked:
                attempts.append({**payload, "outcome": "blocked"})
                raise self._failure(attempts, "safety_blocked")
            if self._is_usable(reply):
                attempts.append({**payload, "outcome": "success"})
                return GeminiResult(reply.text, self._audit(attempts, payload["model"], None))
            attempts.append({**payload, "outcome": "unusable"})
            reason = "truncated_response" if reply.truncated else "empty_response"

        settings = self._settings
        if not (
            fallback_eligible
            and not fallback_attempted
            and settings.llm_fallback_enabled
            and estimated_input_tokens <= settings.llm_fallback_input_token_limit
        ):
            raise self._failure(attempts, reason)
        try:
            reply, payload = self._call(
                self._fallback_model, prompt, max_tokens=settings.llm_fallback_max_output_tokens
            )
        except LLMGenerationError as error:
            attempts.append({**error.raw_payload, "outcome": "error"})
            raise self._failure(attempts, reason) from None
        if reply.blocked or not self._is_usable(reply):
            attempts.append({**payload, "outcome": "unusable"})
            raise self._failure(attempts, reason)
        attempts.append({**payload, "outcome": "success"})
        return GeminiResult(reply.text, self._audit(attempts, payload["model"], reason))

    def _single_attempt(
        self, prompt: str, declarations: list[dict] | None = None
    ) -> tuple[ProviderReply, dict[str, Any]]:
        return self._call(self._model, prompt, declarations or [])

    def _call(
        self,
        model: str,
        prompt: str,
        declarations: list[dict] | None = None,
        *,
        max_tokens: int | None = None,
    ) -> tuple[ProviderReply, dict[str, Any]]:
        headers, body = self._build_request(
            model, prompt, declarations or [], max_tokens or self._settings.llm_max_output_tokens
        )
        started = perf_counter()
        try:
            with httpx.Client(
                transport=self._transport, timeout=self._settings.llm_timeout_seconds
            ) as client:
                response = client.post(self.url, headers=headers, json=body)
            response.raise_for_status()
            reply = self._read_reply(response.json())
        except httpx.TimeoutException:
            raise self._error(model, "timeout", recoverable=True) from None
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            category = (
                "rate_limited" if code == 429 else "server_error" if code >= 500 else "http_error"
            )
            raise self._error(
                model, category, recoverable=code in _RECOVERABLE_STATUS, status=code
            ) from None
        except httpx.HTTPError:
            raise self._error(model, "connection_error") from None
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            raise self._error(model, "invalid_response") from None
        payload = {
            "provider": self.provider,
            "model": reply.model or model,
            "requested_model": model,
            "input_tokens": reply.input_tokens,
            "output_tokens": reply.output_tokens,
            "total_tokens": reply.total_tokens,
            "finish_reason": reply.finish_reason,
            "latency_ms": round((perf_counter() - started) * 1000),
        }
        return reply, payload

    def _error(
        self,
        model: str,
        category: str,
        *,
        recoverable: bool = False,
        status: int | None = None,
    ) -> LLMGenerationError:
        return LLMGenerationError(
            {
                "provider": self.provider,
                "model": model,
                "requested_model": model,
                "error": category,
                "status_code": status,
                "recoverable": recoverable,
            }
        )

    @staticmethod
    def _is_usable(reply: ProviderReply) -> bool:
        return bool(reply.text.strip()) and not reply.truncated

    def _failure(self, attempts: list[dict], reason: str) -> LLMGenerationError:
        return LLMGenerationError(self._audit(attempts, None, reason))

    def _audit(
        self, attempts: list[dict], used_model: str | None, reason: str | None
    ) -> dict[str, Any]:
        def total(field: str) -> int | None:
            values = [item[field] for item in attempts if isinstance(item.get(field), int)]
            return sum(values) if values else None

        return {
            "provider": self.provider,
            "model": used_model or self._model,
            "requested_model": self._model,
            "used_model": used_model,
            "fallback_used": len(attempts) > 1,
            "fallback_reason": reason,
            "attempt_count": len(attempts),
            "attempts": attempts,
            **{field: total(field) for field in _TOKEN_FIELDS},
        }
