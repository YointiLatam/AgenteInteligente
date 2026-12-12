import pytest
from pydantic import SecretStr

from app.integrations.gemini import GeminiClient, GeminiNotConfigured
from app.integrations.settings import IntegrationsSettings
from app.knowledge.ingestion import GeminiEmbedder, IngestionConfigurationError
from app.knowledge.settings import KnowledgeSettings


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_gemini_key_is_not_configured(value):
    settings = IntegrationsSettings(_env_file=None, gemini_api_key=SecretStr(value))
    with pytest.raises(GeminiNotConfigured):
        GeminiClient(settings)


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_gemini_key_cannot_build_an_embedder(value):
    settings = KnowledgeSettings(_env_file=None, gemini_api_key=SecretStr(value))
    with pytest.raises(IngestionConfigurationError):
        GeminiEmbedder(settings)
