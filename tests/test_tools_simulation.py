"""Critical social tools are simulated only in an explicit local sandbox without credentials."""

import pytest

from app.integrations.settings import IntegrationsSettings
from app.tools.audit import ToolStatus
from app.tools.catalog.google_calendar import CalendarCreateEvent
from app.tools.catalog.instagram import InstagramPublishPhoto
from app.tools.catalog.meta import MetaPublishPagePost
from app.tools.catalog.whatsapp import WhatsAppSendMessage
from app.tools.catalog.x import XPublishPost
from app.tools.orders import OrdersSettings

CASES = [
    (XPublishPost, {"text": "hola"}, {"x_bearer_token": "t"}),
    (XPublishPost, {"text": "hola"}, {"x_refresh_token": "t"}),
    (WhatsAppSendMessage, {"to": "51999999999", "body": "hola"}, {"whatsapp_access_token": "t"}),
    (MetaPublishPagePost, {"message": "hola"}, {"meta_access_token": "t"}),
    (
        InstagramPublishPhoto,
        {"image_url": "https://cdn.example.com/a.jpg"},
        {"meta_access_token": "t"},
    ),
    (
        CalendarCreateEvent,
        {
            "summary": "Demo",
            "start": "2030-01-01T10:00:00-05:00",
            "end": "2030-01-01T11:00:00-05:00",
        },
        {"google_refresh_token": "t"},
    ),
]


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # no .env
    for name in (
        "ENVIRONMENT",
        "INTEGRATIONS_SANDBOX",
        "META_ACCESS_TOKEN",
        "META_PAGE_ID",
        "WHATSAPP_ACCESS_TOKEN",
        "WHATSAPP_PHONE_NUMBER_ID",
        "X_BEARER_TOKEN",
        "X_CLIENT_ID",
        "X_CLIENT_SECRET",
        "X_REFRESH_TOKEN",
        "GOOGLE_REFRESH_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)


async def _run(tool_class, args, **settings):
    tool = tool_class(settings=IntegrationsSettings(**settings))
    return await tool.run(args, approved=True)


@pytest.mark.anyio
@pytest.mark.parametrize("tool_class,args,_", CASES)
async def test_local_sandbox_without_credentials_simulates(monkeypatch, tool_class, args, _):
    monkeypatch.setenv("ENVIRONMENT", "local")
    result = await _run(tool_class, args)
    assert result.status == ToolStatus.EXECUTED
    assert result.data["simulated"] is True
    assert "no se envió" in result.data["notice"]


@pytest.mark.anyio
@pytest.mark.parametrize("environment", [None, "staging", "production"])
@pytest.mark.parametrize("tool_class,args,_", CASES)
async def test_never_simulates_outside_explicit_local(
    monkeypatch, environment, tool_class, args, _
):
    if environment:
        monkeypatch.setenv("ENVIRONMENT", environment)
    result = await _run(tool_class, args)
    assert result.status == ToolStatus.FAILED
    assert result.error.code == "not_configured"


@pytest.mark.anyio
async def test_never_simulates_with_the_sandbox_off(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("INTEGRATIONS_SANDBOX", "false")
    result = await _run(XPublishPost, {"text": "hola"})
    assert result.status == ToolStatus.FAILED


@pytest.mark.parametrize("tool_class,args,credentials", CASES)
def test_credentials_disable_the_simulation(monkeypatch, tool_class, args, credentials):
    monkeypatch.setenv("ENVIRONMENT", "local")
    assert tool_class(settings=IntegrationsSettings(**credentials)).simulates() is False


@pytest.mark.anyio
async def test_unapproved_call_is_still_pending(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "local")
    result = await XPublishPost(settings=IntegrationsSettings()).run({"text": "hola"})
    assert result.status == ToolStatus.PENDING_APPROVAL


def test_empty_orders_url_keeps_the_default(monkeypatch):
    monkeypatch.setenv("ORDERS_DATABASE_URL", "")
    assert OrdersSettings().orders_database_url.startswith("postgresql://")
