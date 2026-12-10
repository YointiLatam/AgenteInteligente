"""Admin-only metrics computed from persisted messages and tool executions."""

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status

from app.admin.rbac import AdminUser, require_role
from app.admin.repository import AdminStoreError, AdminStoreOpener, get_admin_store_opener
from app.observability.metrics import (
    PriceBook,
    build_cost,
    build_latency,
    build_tokens,
    build_tools,
    load_price_book,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["administración"])

WINDOWS = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


def get_model_prices() -> PriceBook:
    """Dependency so tests do not depend on the local environment."""
    return load_price_book()


@router.get("/metrics")
def metrics(
    _: Annotated[AdminUser, Depends(require_role("admin"))],
    opener: Annotated[AdminStoreOpener, Depends(get_admin_store_opener)],
    prices: Annotated[PriceBook, Depends(get_model_prices)],
    window: Literal["1h", "24h", "7d", "30d"] = "24h",
) -> dict[str, Any]:
    until = datetime.now(UTC)
    since = until - WINDOWS[window]
    try:
        with opener() as store:
            usage = store.usage_by_model(since, until)
            response = store.response_latency(since, until)
            model = store.model_latency(since, until)
            audit = store.tool_audit_counts(since, until)
            decisions = store.tool_decision_counts(since, until)
    except AdminStoreError:
        logger.exception("Falló la consulta de métricas")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Servicio de administración no disponible"
        ) from None
    return {
        "window": {"key": window, "since": since.isoformat(), "until": until.isoformat()},
        "tokens": build_tokens(usage),
        "latency": {"response": build_latency(response), "model": build_latency(model)},
        "tools": build_tools(audit, decisions),
        "cost": build_cost(usage, prices),
    }
