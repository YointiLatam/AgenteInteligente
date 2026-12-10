"""Provider selection through ``LLM_PROVIDER`` (gemini, openai or anthropic)."""

from __future__ import annotations

from app.integrations.gemini import GeminiClient
from app.integrations.settings import get_integrations_settings
from app.llm.anthropic_client import AnthropicClient
from app.llm.errors import LLMNotConfigured
from app.llm.openai_client import OpenAIClient
from app.llm.settings import LLMSettings


def build_llm_client(
    settings: LLMSettings | None = None,
) -> GeminiClient | OpenAIClient | AnthropicClient:
    """Raise ``GeminiNotConfigured`` (or a subclass) when the provider cannot be built."""
    configured = settings or LLMSettings()
    provider = configured.llm_provider.strip().lower()
    if provider in {"", "gemini"}:
        return GeminiClient(get_integrations_settings())
    if provider == "openai":
        return OpenAIClient(configured)
    if provider == "anthropic":
        return AnthropicClient(configured)
    raise LLMNotConfigured("LLM_PROVIDER must be gemini, openai or anthropic")
