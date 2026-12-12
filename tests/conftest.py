import pytest


@pytest.fixture(autouse=True)
def no_real_credentials(monkeypatch):
    # Tests must never reach a real provider, even when the developer's shell exports keys.
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    # A developer .env with ENVIRONMENT=local would make critical social tools simulate.
    monkeypatch.setenv("ENVIRONMENT", "test")
    # Graph tests script the router model; production defaults to the rules router.
    monkeypatch.setenv("AGENT_ROUTER_MODE", "llm")
    from app.integrations.settings import get_integrations_settings

    get_integrations_settings.cache_clear()
    yield
    get_integrations_settings.cache_clear()


@pytest.fixture
def anyio_backend() -> str:
    # Los tests async usan el plugin de anyio (ya viene con FastAPI) y solo asyncio.
    return "asyncio"
