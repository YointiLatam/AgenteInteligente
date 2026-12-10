"""Provider errors, compatible with the Gemini ones existing callers already handle."""

from app.integrations.gemini import GeminiGenerationError, GeminiNotConfigured


class LLMNotConfigured(GeminiNotConfigured):
    """The selected provider is unknown or its credential is missing (wiring answers 503)."""


class LLMGenerationError(GeminiGenerationError):
    """No usable result; ``raw_payload`` keeps the safe audit data, never bodies or keys."""

    def __init__(self, raw_payload: dict) -> None:
        super().__init__(raw_payload)
        self.args = ("The LLM generation did not produce a usable response",)
