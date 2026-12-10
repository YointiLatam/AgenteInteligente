"""Contract shared by every LLM provider.

A provider client exposes:

- ``generate(prompt) -> GeminiResult``-like object (``text``, ``raw_payload``)
- ``generate_with_fallback(prompt, *, fallback_eligible, estimated_input_tokens,
  fallback_attempted=False)`` with the same return shape
- ``generate_with_tools(prompt, declarations) -> LLMToolResult``

``declarations`` is the list returned by ``app.tools.registry.ToolRegistry.declarations()``.
``raw_payload`` keys used for metrics: ``provider``, ``model``, ``input_tokens``,
``output_tokens``, ``total_tokens``, ``latency_ms``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolCallRequest:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LLMToolResult:
    text: str
    raw_payload: dict[str, Any]
    tool_call: ToolCallRequest | None = None
