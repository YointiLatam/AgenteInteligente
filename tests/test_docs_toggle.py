import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app

DOC_PATHS = ["/docs", "/redoc", "/openapi.json"]


@pytest.fixture(autouse=True)
def _fresh_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client(monkeypatch, **env) -> TestClient:
    for key in ("ENVIRONMENT", "DOCS_ENABLED"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    return TestClient(create_app())


@pytest.mark.parametrize("path", DOC_PATHS)
def test_docs_are_available_in_the_local_environment(monkeypatch, path):
    assert _client(monkeypatch, ENVIRONMENT="local").get(path).status_code == 200


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize("path", DOC_PATHS)
def test_docs_are_not_exposed_in_staging_or_production(monkeypatch, environment, path):
    assert _client(monkeypatch, ENVIRONMENT=environment).get(path).status_code == 404


def test_the_swagger_oauth_redirect_is_not_exposed_in_production_either(monkeypatch):
    client = _client(monkeypatch, ENVIRONMENT="production")

    assert client.get("/docs/oauth2-redirect").status_code == 404


def test_an_explicit_setting_overrides_the_environment(monkeypatch):
    on = _client(monkeypatch, ENVIRONMENT="production", DOCS_ENABLED="true")
    off = _client(monkeypatch, ENVIRONMENT="local", DOCS_ENABLED="false")

    assert on.get("/openapi.json").status_code == 200
    assert off.get("/openapi.json").status_code == 404


def test_the_api_itself_keeps_working_without_docs(monkeypatch):
    client = _client(monkeypatch, ENVIRONMENT="production")

    assert client.get("/health").status_code == 200


def test_docs_default_is_automatic_and_secure():
    assert Settings(_env_file=None, environment="local").docs_are_enabled is True
    assert Settings(_env_file=None, environment="production").docs_are_enabled is False
    assert Settings(_env_file=None, environment="staging").docs_are_enabled is False
    assert Settings(_env_file=None, environment="").docs_are_enabled is False
