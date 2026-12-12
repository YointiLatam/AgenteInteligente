import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.integrations.clients import Provider, is_configured
from app.integrations.oauth import GOOGLE_TOKEN_URL, TokenHub
from app.integrations.settings import IntegrationsSettings
from app.tools.audit import InMemoryAuditSink, ToolStatus
from app.tools.catalog.google_calendar import (
    CalendarCreateEvent,
    CalendarListEvents,
    _event_id,
)
from app.tools.registry import build_default_registry

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def no_google_env(monkeypatch):
    # A developer .env or shell with real GOOGLE_* values must never reach these tests.
    for name in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
        monkeypatch.delenv(name, raising=False)

LIMA = ZoneInfo("America/Lima")
CONFIG = {
    "google_client_id": "cliente.apps.googleusercontent.com",
    "google_client_secret": "secreto",
    "google_refresh_token": "1//refresh",
}


def settings(**overrides) -> IntegrationsSettings:
    return IntegrationsSettings(_env_file=None, **{**CONFIG, **overrides})


def tomorrow_at(hour: int) -> datetime:
    return datetime.combine(
        datetime.now(LIMA).date() + timedelta(days=1), datetime.min.time()
    ).replace(hour=hour)


class FakeGoogle:
    """OAuth token endpoint plus the Calendar events endpoints, recording every request."""

    def __init__(self, items=None, create_status=200, existing=None):
        self.requests: list[httpx.Request] = []
        self.items = items or []
        self.create_status = create_status
        self.existing = existing
        self.token_calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if str(request.url) == GOOGLE_TOKEN_URL:
            self.token_calls += 1
            form = dict(httpx.QueryParams(request.content.decode()))
            assert form["grant_type"] == "refresh_token"
            assert form["refresh_token"] == "1//refresh"
            assert form["client_secret"] == "secreto"
            return httpx.Response(200, json={"access_token": "ya29.token", "expires_in": 3599})
        assert request.headers["authorization"] == "Bearer ya29.token"
        assert request.url.path.startswith("/calendar/v3/calendars/primary/events")
        if request.method == "GET" and request.url.path.endswith("/events"):
            return httpx.Response(200, json={"items": self.items})
        if request.method == "GET":
            return httpx.Response(200, json=self.existing)
        body = json.loads(request.content)
        if self.create_status != 200:
            return httpx.Response(self.create_status, json={"error": {"code": 409}})
        return httpx.Response(
            200, json={**body, "htmlLink": "https://calendar.google.com/e/1", "status": "confirmed"}
        )

    def calendar_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if str(r.url) != GOOGLE_TOKEN_URL]


def tool(tool_class, google: FakeGoogle, **overrides):
    config = settings(**overrides)
    instance = tool_class(settings=config, audit=InMemoryAuditSink())
    instance._hub = TokenHub(config, transport=httpx.MockTransport(google))
    return instance


@pytest.fixture
def mock_calendar_transport(monkeypatch):
    """Route the Calendar client (built by build_client) through the same fake."""
    import app.integrations.clients as clients

    original = clients.httpx.AsyncClient

    def factory(google: FakeGoogle):
        def client(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(google)
            return original(*args, **kwargs)

        monkeypatch.setattr(clients.httpx, "AsyncClient", client)

    return factory


# ---- configuration -----------------------------------------------------------------------


def test_registered_with_valid_gemini_declarations():
    registry = build_default_registry()
    create = registry.get("calendar_create_event")

    assert registry.get("calendar_list_events").critical is False
    assert create.critical is True
    params = create.declaration()["parameters"]
    assert set(params["required"]) == {"summary", "start", "end"}
    assert params["properties"]["start"]["format"] == "date-time"


def test_configured_only_with_client_and_refresh_token():
    assert is_configured(Provider.GOOGLE_CALENDAR, settings())
    assert not is_configured(Provider.GOOGLE_CALENDAR, settings(google_refresh_token=None))
    assert not is_configured(Provider.GOOGLE_CALENDAR, IntegrationsSettings(_env_file=None))


async def test_without_credentials_reports_not_configured():
    result = await CalendarListEvents(settings=IntegrationsSettings(_env_file=None)).run({})

    assert result.status == ToolStatus.FAILED
    assert result.error.code == "not_configured"
    assert "GOOGLE_REFRESH_TOKEN" in result.error.message


# ---- calendar_list_events -----------------------------------------------------------------

ITEMS = [
    {
        "id": "a1",
        "status": "confirmed",
        "summary": "Reunión con cliente",
        "start": {"dateTime": "2026-12-14T10:00:00-05:00"},
        "end": {"dateTime": "2026-12-14T11:00:00-05:00"},
        "attendees": [{"email": "cliente@example.com"}],
        "htmlLink": "https://calendar.google.com/e/a1",
    },
    {"id": "a2", "status": "cancelled", "start": {"date": "2026-12-15"}},
    {
        "id": "a3",
        "status": "confirmed",
        "start": {"date": "2026-12-16"},
        "end": {"date": "2026-12-17"},
    },
]


async def test_list_shows_only_busy_slots_by_default(mock_calendar_transport):
    google = FakeGoogle(items=ITEMS)
    mock_calendar_transport(google)

    result = await tool(CalendarListEvents, google).run({"time_min": "2026-12-14T00:00:00"})

    assert result.status == ToolStatus.EXECUTED
    assert result.data["events"] == [
        {"start": "2026-12-14T10:00:00-05:00", "end": "2026-12-14T11:00:00-05:00", "busy": True},
        {"start": "2026-12-16", "end": "2026-12-17", "busy": True},
    ]
    assert "Reunión con cliente" not in json.dumps(result.data)
    params = google.calendar_requests()[0].url.params
    assert params["timeMin"] == "2026-12-14T00:00:00-05:00"
    assert params["timeMax"] == "2026-12-21T00:00:00-05:00"
    assert params["singleEvents"] == "true"
    assert params["timeZone"] == "America/Lima"
    assert google.token_calls == 1


async def test_list_shows_details_when_enabled(mock_calendar_transport):
    google = FakeGoogle(items=ITEMS[:1])
    mock_calendar_transport(google)

    result = await tool(CalendarListEvents, google, google_calendar_show_details=True).run({})

    event = result.data["events"][0]
    assert event["summary"] == "Reunión con cliente"
    assert event["link"] == "https://calendar.google.com/e/a1"
    assert "attendees" not in event


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"time_min": "2026-12-14T10:00:00", "time_max": "2026-12-14T09:00:00"}, "posterior"),
        ({"time_min": "2026-12-01T00:00:00", "time_max": "2027-01-15T00:00:00"}, "31 días"),
    ],
)
async def test_list_rejects_bad_ranges(mock_calendar_transport, args, message):
    google = FakeGoogle()
    mock_calendar_transport(google)

    result = await tool(CalendarListEvents, google).run(args)

    assert result.error.code == "invalid_arguments"
    assert message in result.error.message
    assert google.calendar_requests() == []


async def test_access_token_is_reused_until_it_expires(mock_calendar_transport):
    google = FakeGoogle()
    mock_calendar_transport(google)
    instance = tool(CalendarListEvents, google)

    await instance.run({})
    await instance.run({})

    assert google.token_calls == 1


async def test_revoked_refresh_token_fails_without_retrying(mock_calendar_transport):
    def revoked(request):
        return httpx.Response(400, json={"error": "invalid_grant"})

    mock_calendar_transport(revoked)
    config = settings()
    instance = CalendarListEvents(settings=config)
    instance._hub = TokenHub(config, transport=httpx.MockTransport(revoked))

    result = await instance.run({})

    assert result.status == ToolStatus.FAILED
    assert result.error.code == "upstream_error"


# ---- calendar_create_event ----------------------------------------------------------------


def event_args(**overrides):
    start = tomorrow_at(10)
    return {
        "summary": "Visita al departamento",
        "start": start.isoformat(),
        "end": (start + timedelta(minutes=30)).isoformat(),
        "attendees": ["Cliente@Example.com "],
        **overrides,
    }


async def test_create_waits_for_approval(mock_calendar_transport):
    google = FakeGoogle()
    mock_calendar_transport(google)

    result = await tool(CalendarCreateEvent, google).run(event_args())

    assert result.status == ToolStatus.PENDING_APPROVAL
    assert google.requests == []


async def test_create_after_approval_sends_invitations(mock_calendar_transport):
    google = FakeGoogle()
    mock_calendar_transport(google)

    result = await tool(CalendarCreateEvent, google).run(event_args(), approved=True)

    assert result.status == ToolStatus.EXECUTED
    assert result.data["already_existed"] is False
    assert result.data["attendees"] == ["cliente@example.com"]
    request = google.calendar_requests()[0]
    body = json.loads(request.content)
    assert request.url.params["sendUpdates"] == "all"
    assert body["start"] == {
        "dateTime": tomorrow_at(10).replace(tzinfo=LIMA).isoformat(),
        "timeZone": "America/Lima",
    }
    assert body["id"].startswith("ai") and len(body["id"]) == 42


async def test_create_without_attendees_sends_no_email(mock_calendar_transport):
    google = FakeGoogle()
    mock_calendar_transport(google)

    await tool(CalendarCreateEvent, google).run(event_args(attendees=[]), approved=True)

    request = google.calendar_requests()[0]
    assert request.url.params["sendUpdates"] == "none"
    assert "attendees" not in json.loads(request.content)


async def test_repeated_request_returns_the_existing_event(mock_calendar_transport):
    existing = {"id": "ai123", "summary": "Visita al departamento", "status": "confirmed"}
    google = FakeGoogle(create_status=409, existing=existing)
    mock_calendar_transport(google)

    result = await tool(CalendarCreateEvent, google).run(event_args(), approved=True)

    assert result.status == ToolStatus.EXECUTED
    assert result.data["already_existed"] is True
    assert [r.method for r in google.calendar_requests()] == ["POST", "GET"]


async def test_identical_event_that_was_cancelled_is_a_conflict(mock_calendar_transport):
    google = FakeGoogle(create_status=409, existing={"id": "ai123", "status": "cancelled"})
    mock_calendar_transport(google)

    result = await tool(CalendarCreateEvent, google).run(event_args(), approved=True)

    assert result.error.code == "conflict"


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"end": tomorrow_at(9).isoformat()}, "posterior"),
        ({"end": tomorrow_at(19).isoformat()}, "8 horas"),
        ({"attendees": ["no-es-correo"]}, "correo no válido"),
        ({"attendees": [f"p{i}@example.com" for i in range(11)]}, "attendees"),
        ({"end": (tomorrow_at(10) + timedelta(hours=1)).isoformat() + "+00:00"}, "zona horaria"),
    ],
)
async def test_create_rejects_invalid_events(mock_calendar_transport, overrides, message):
    google = FakeGoogle()
    mock_calendar_transport(google)

    result = await tool(CalendarCreateEvent, google).run(event_args(**overrides), approved=True)

    assert result.error.code == "invalid_arguments"
    assert message in result.error.message
    assert google.requests == []


async def test_create_rejects_past_events(mock_calendar_transport):
    google = FakeGoogle()
    mock_calendar_transport(google)
    start = datetime.now(LIMA).replace(tzinfo=None) - timedelta(days=1)
    args = event_args(start=start.isoformat(), end=(start + timedelta(hours=1)).isoformat())

    result = await tool(CalendarCreateEvent, google).run(args, approved=True)

    assert result.error.code == "invalid_arguments"
    assert "pasado" in result.error.message
    assert google.calendar_requests() == []


def test_event_id_is_stable_and_valid_base32hex():
    start, end = tomorrow_at(10), tomorrow_at(11)
    first = _event_id("Visita", start, end, ["a@b.com"])

    assert first == _event_id("Visita ", start, end, ["a@b.com"])
    assert first != _event_id("Visita", start, end, [])
    assert set(first) <= set("0123456789abcdefghijklmnopqrstuv")
