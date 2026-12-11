import asyncio
import importlib
import pkgutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import routes
from app.core.config import get_settings
from app.observability.middleware import RequestSpanMiddleware
from app.observability.setup import configure_tracing, flush_tracing
from app.observability.telemetry import get_telemetry


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    await asyncio.to_thread(flush_tracing)


def create_app() -> FastAPI:
    settings = get_settings()
    get_telemetry()
    # Without docs there is no /docs, /redoc or /openapi.json to browse the API contract.
    docs = (
        {}
        if settings.docs_are_enabled
        else {"docs_url": None, "redoc_url": None, "openapi_url": None}
    )
    app = FastAPI(title=settings.app_name, lifespan=_lifespan, **docs)
    configure_tracing()
    if settings.cors_allowed_origins:
        # Only the configured widget embedders; no wildcard and no cookies/credentials.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allowed_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-API-Key"],
            max_age=settings.cors_max_age,
        )
    # Added last so it is the outermost middleware and also times CORS preflights.
    app.add_middleware(RequestSpanMiddleware)
    # Cada módulo de app/api/routes que exponga `router` se registra solo:
    # agregar un endpoint nuevo no obliga a editar este archivo.
    for module in pkgutil.iter_modules(routes.__path__):
        app.include_router(importlib.import_module(f"{routes.__name__}.{module.name}").router)
    return app


app = create_app()
