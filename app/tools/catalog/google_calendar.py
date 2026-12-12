"""Google Calendar of the company account (yointilatam@gmail.com).

Credentials never reach the model: the Tool Hub renews the OAuth2 access token from the refresh
token in the environment (``GOOGLE_CLIENT_ID``, ``GOOGLE_CLIENT_SECRET``,
``GOOGLE_REFRESH_TOKEN``). Reading is free; creating an event is critical and waits for a human
approval (HITL).
"""

import hashlib
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator, model_validator

from app.integrations.clients import (
    Provider,
    ProviderNotConfigured,
    build_client,
    google_calendar_configured,
)
from app.integrations.oauth import TokenHub, get_token_hub
from app.tools.base import BaseTool, ToolError

MAX_RANGE = timedelta(days=31)
MAX_EVENT = timedelta(hours=8)
_EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class _CalendarTool(BaseTool):
    provider = Provider.GOOGLE_CALENDAR
    _hub: TokenHub | None = None  # tests may inject one

    def http_client(self):
        settings = self._settings_or_default()
        if not google_calendar_configured(settings):
            raise ToolError(
                "not_configured",
                "Faltan GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET o GOOGLE_REFRESH_TOKEN",
            )
        if self._hub is None:
            self._hub = TokenHub(self._settings) if self._settings else get_token_hub()
        try:
            return build_client(Provider.GOOGLE_CALENDAR, settings, self.timeout, hub=self._hub)
        except ProviderNotConfigured as exc:
            raise ToolError("not_configured", str(exc)) from exc

    def _zone(self) -> ZoneInfo:
        return ZoneInfo(self._settings_or_default().google_calendar_timezone)

    def _local(self, value: datetime) -> datetime:
        """A naive date-time is read in the calendar's time zone (America/Lima by default)."""
        zone = self._zone()
        return value.replace(tzinfo=zone) if value.tzinfo is None else value.astimezone(zone)

    def _events_path(self) -> str:
        return f"/calendars/{self._settings_or_default().google_calendar_id}/events"


class ListEventsInput(BaseModel):
    time_min: datetime | None = Field(
        default=None,
        description="Inicio (ISO 8601; hora de Lima si no lleva zona). Por defecto, ahora",
    )
    time_max: datetime | None = Field(
        default=None,
        description="Hasta cuándo buscar (ISO 8601). Por defecto, 7 días después del inicio",
    )
    max_results: int = Field(default=10, ge=1, le=50, description="Máximo de eventos a devolver")


class CalendarListEvents(_CalendarTool):
    name = "calendar_list_events"
    description = (
        "Consulta los eventos y horarios ocupados del calendario de la empresa en un rango de "
        "fechas (máximo 31 días). Solo lectura."
    )
    input_model = ListEventsInput

    async def execute(self, args: ListEventsInput) -> dict:
        start = self._local(args.time_min) if args.time_min else datetime.now(self._zone())
        end = self._local(args.time_max) if args.time_max else start + timedelta(days=7)
        if end <= start:
            raise ToolError("invalid_arguments", "El fin del rango debe ser posterior al inicio")
        if end - start > MAX_RANGE:
            raise ToolError("invalid_arguments", "El rango no puede superar 31 días")
        settings = self._settings_or_default()
        async with self.http_client() as client:
            response = await client.get(
                self._events_path(),
                params={
                    "timeMin": start.isoformat(),
                    "timeMax": end.isoformat(),
                    "singleEvents": "true",
                    "orderBy": "startTime",
                    "maxResults": args.max_results,
                    "timeZone": settings.google_calendar_timezone,
                },
            )
            response.raise_for_status()
        events = [
            _event_view(item, settings.google_calendar_show_details)
            for item in response.json().get("items", [])
            if item.get("status") != "cancelled"
        ]
        return {
            "time_min": start.isoformat(),
            "time_max": end.isoformat(),
            "time_zone": settings.google_calendar_timezone,
            "events": events,
        }


def _when(value: dict | None) -> str | None:
    if not value:
        return None
    return value.get("dateTime") or value.get("date")


def _event_view(item: dict, show_details: bool) -> dict:
    view = {"start": _when(item.get("start")), "end": _when(item.get("end"))}
    if not show_details:
        return {**view, "busy": True}
    return {
        **view,
        "id": item.get("id"),
        "summary": item.get("summary") or "(sin título)",
        "location": item.get("location"),
        "link": item.get("htmlLink"),
    }


class CreateEventInput(BaseModel):
    summary: str = Field(min_length=1, max_length=200, description="Título del evento")
    start: datetime = Field(description="Inicio (ISO 8601; hora de Lima si no lleva zona)")
    end: datetime = Field(description="Fin (ISO 8601); máximo 8 horas después del inicio")
    description: str | None = Field(default=None, max_length=2000, description="Detalle")
    attendees: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Correos de los invitados (opcional, máximo 10); reciben la invitación",
    )

    @field_validator("attendees")
    @classmethod
    def _emails(cls, value: list[str]) -> list[str]:
        cleaned = [email.strip().lower() for email in value]
        for email in cleaned:
            if not re.match(_EMAIL, email):
                raise ValueError(f"correo no válido: {email}")
        return sorted(set(cleaned))

    @model_validator(mode="after")
    def _range(self) -> "CreateEventInput":
        start, end = self.start, self.end
        if (start.tzinfo is None) != (end.tzinfo is None):
            raise ValueError("inicio y fin deben indicar la zona horaria los dos, o ninguno")
        if end <= start:
            raise ValueError("el fin debe ser posterior al inicio")
        if end - start > MAX_EVENT:
            raise ValueError("el evento no puede durar más de 8 horas")
        return self


class CalendarCreateEvent(_CalendarTool):
    name = "calendar_create_event"
    description = (
        "Crea un evento en el calendario de la empresa y envía la invitación a los correos "
        "indicados. Requiere aprobación."
    )
    input_model = CreateEventInput
    critical = True
    # The event id is derived from its content, so a repeated request finds the existing event
    # (HTTP 409) instead of creating a second one.
    retry_safe = True

    async def execute(self, args: CreateEventInput) -> dict:
        start, end = self._local(args.start), self._local(args.end)
        if start < datetime.now(UTC):
            raise ToolError("invalid_arguments", "No se pueden crear eventos en el pasado")
        zone = self._settings_or_default().google_calendar_timezone
        event_id = _event_id(args.summary, start, end, args.attendees)
        body = {
            "id": event_id,
            "summary": args.summary,
            "start": {"dateTime": start.isoformat(), "timeZone": zone},
            "end": {"dateTime": end.isoformat(), "timeZone": zone},
        }
        if args.description:
            body["description"] = args.description
        if args.attendees:
            body["attendees"] = [{"email": email} for email in args.attendees]
        params = {"sendUpdates": "all" if args.attendees else "none"}
        async with self.http_client() as client:
            response = await client.post(self._events_path(), params=params, json=body)
            if response.status_code == 409:  # same event already created (e.g. a retry)
                existing = await client.get(f"{self._events_path()}/{event_id}")
                existing.raise_for_status()
                if existing.json().get("status") == "cancelled":
                    raise ToolError(
                        "conflict",
                        "Ya hubo un evento idéntico que se canceló; cambia el título o el horario",
                    )
                return {**_created(existing.json()), "already_existed": True}
            response.raise_for_status()
        return {**_created(response.json()), "already_existed": False}


def _event_id(summary: str, start: datetime, end: datetime, attendees: list[str]) -> str:
    """Google accepts ids in base32hex (a-v, 0-9); a sha256 hex digest is a valid one."""
    key = "|".join([summary.strip(), start.isoformat(), end.isoformat(), *attendees])
    return "ai" + hashlib.sha256(key.encode()).hexdigest()[:40]


def _created(item: dict) -> dict:
    return {
        "event_id": item.get("id"),
        "summary": item.get("summary"),
        "start": _when(item.get("start")),
        "end": _when(item.get("end")),
        "link": item.get("htmlLink"),
        "attendees": [a.get("email") for a in item.get("attendees", [])],
    }


TOOLS = [CalendarListEvents, CalendarCreateEvent]
