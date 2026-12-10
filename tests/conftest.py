import pytest


@pytest.fixture(autouse=True)
def no_real_credentials(monkeypatch):
    # Tests must never reach a real provider, even when the developer's shell exports keys.
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    # A developer .env with ENVIRONMENT=local would make critical social tools simulate.
    monkeypatch.setenv("ENVIRONMENT", "test")


@pytest.fixture
def anyio_backend() -> str:
    # Los tests async usan el plugin de anyio (ya viene con FastAPI) y solo asyncio.
    return "asyncio"
