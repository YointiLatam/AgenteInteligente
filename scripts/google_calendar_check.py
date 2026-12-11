"""Comprueba en vivo la conexión con Google Calendar (necesita las variables GOOGLE_* en .env).

Uso::

    poetry run python scripts/google_calendar_check.py           # lista los próximos 7 días
    poetry run python scripts/google_calendar_check.py --crear   # además crea un evento de prueba

``--crear`` ejecuta la herramienta como si la acción ya estuviera aprobada: úsalo solo para
probar, y borra el evento después desde Google Calendar.
"""

import argparse
import asyncio
import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.integrations.settings import get_integrations_settings
from app.tools.catalog.google_calendar import CalendarCreateEvent, CalendarListEvents


def _show(title: str, result) -> bool:
    print(f"== {title}: {result.status.value}")
    payload = result.data if result.data is not None else result.error.model_dump()
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return result.error is None


async def main(create: bool) -> int:
    ok = _show("Consulta", await CalendarListEvents().run({}))
    if create and ok:
        zone = ZoneInfo(get_integrations_settings().google_calendar_timezone)
        start = datetime.combine(datetime.now(zone).date() + timedelta(days=1), time(10, 0))
        event = {
            "summary": "Prueba del agente (borrar)",
            "start": start.isoformat(),
            "end": (start + timedelta(minutes=15)).isoformat(),
        }
        ok = _show("Creación", await CalendarCreateEvent().run(event, approved=True))
    return 0 if ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--crear", action="store_true", help="crear un evento de prueba")
    raise SystemExit(asyncio.run(main(parser.parse_args().crear)))
