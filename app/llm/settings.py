"""Environment configuration of the multi-LLM layer.

Model ids are plain defaults that can be overridden; nothing assumes they are current or
available to a given account.
"""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMSettings(BaseSettings):
    # Empty assignments (NAME=) keep the default instead of overriding it or failing to parse.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    llm_provider: str = "gemini"

    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    openai_fallback_model: str = "gpt-4o"

    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-opus-5-5"
    anthropic_fallback_model: str = "claude-sonnet-5-5"
    # Server-side re-run of a safety refusal; only sent for models that accept the parameter.
    anthropic_refusal_fallback: bool = True

    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_max_output_tokens: int = Field(default=16_000, ge=1)
    llm_fallback_enabled: bool = False
    llm_fallback_input_token_limit: int = Field(default=8_000, ge=1)
    llm_fallback_max_output_tokens: int = Field(default=2_048, ge=1)
