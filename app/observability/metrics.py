"""Turns the aggregated rows of the admin store into the metrics report. Pure, plus price config.

Prices are never built in: they come from ``METRICS_MODEL_PRICES``, a JSON object keyed by model
id with ``input`` and ``output`` prices in USD per million tokens.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

CURRENCY = "USD"
PER_TOKENS = 1_000_000

Rows = list[dict[str, Any]]


class ModelPrice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input: float = Field(ge=0, allow_inf_nan=False)
    output: float = Field(ge=0, allow_inf_nan=False)


@dataclass(frozen=True)
class PriceBook:
    status: Literal["configured", "not_configured", "invalid_configuration"]
    prices: dict[str, ModelPrice]


class _PriceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    metrics_model_prices: str = ""


def load_price_book() -> PriceBook:
    raw = _PriceSettings().metrics_model_prices.strip()
    if not raw:
        return PriceBook("not_configured", {})
    try:
        prices = TypeAdapter(dict[str, ModelPrice]).validate_json(raw)
    except ValidationError:
        logger.warning("METRICS_MODEL_PRICES no es válido; no se calculan costos")
        return PriceBook("invalid_configuration", {})
    return PriceBook("configured" if prices else "not_configured", prices)


def _int(value: Any) -> int:
    return int(value or 0)


def build_tokens(rows: Rows) -> dict[str, Any]:
    """Rows without a model are agent messages whose payload carries no model usage."""
    by_model = [
        {
            "model": r["model"],
            "provider": r["provider"],
            "calls": _int(r["calls"]),
            "input": _int(r["input_tokens"]),
            "output": _int(r["output_tokens"]),
            "total": _int(r["total_tokens"]),
        }
        for r in rows
        if r["model"] is not None
    ]

    def total(key: str) -> int:
        return sum(item[key] for item in by_model)

    return {
        "input": total("input"),
        "output": total("output"),
        "total": total("total"),
        "model_calls": total("calls"),
        "messages_without_usage": sum(_int(r["calls"]) for r in rows if r["model"] is None),
        "by_model": by_model,
    }


def build_cost(rows: Rows, book: PriceBook) -> dict[str, Any]:
    """Estimated cost per model. A model with tokens but no price makes the total partial."""
    result: dict[str, Any] = {
        "status": book.status,
        "currency": CURRENCY,
        "total": None,
        "by_model": [],
        "unpriced_models": [],
    }
    if book.status != "configured":
        return result
    costs: dict[str, float] = {}
    unpriced: set[str] = set()
    for row in rows:
        model = row["model"]
        input_tokens = _int(row["input_tokens"])
        output_tokens = _int(row["output_tokens"])
        # Gemini bills thinking tokens as output and reports them apart from the answer tokens.
        if row["provider"] == "gemini":
            output_tokens += _int(row["thinking_tokens"])
        if model is None or not (input_tokens or output_tokens):
            continue
        price = book.prices.get(model) or book.prices.get(row["requested_model"] or "")
        if price is None:
            unpriced.add(model)
            continue
        amount = (input_tokens * price.input + output_tokens * price.output) / PER_TOKENS
        costs[model] = costs.get(model, 0.0) + amount
    result["status"] = "partial" if unpriced else "complete"
    result["total"] = round(sum(costs.values()), 6)
    result["by_model"] = [
        {"model": model, "cost": round(amount, 6)} for model, amount in sorted(costs.items())
    ]
    result["unpriced_models"] = sorted(unpriced)
    return result


def build_latency(row: dict[str, Any]) -> dict[str, int | None]:
    def milliseconds(value: Any) -> int | None:
        return None if value is None else round(float(value))

    return {
        "count": _int(row.get("count")),
        "p50_ms": milliseconds(row.get("p50_ms")),
        "p95_ms": milliseconds(row.get("p95_ms")),
    }


def _rate(succeeded: int, failed: int) -> float | None:
    finished = succeeded + failed
    return round(succeeded / finished, 4) if finished else None


_AUDIT_STATUSES = ("executed", "failed", "rejected", "pending_approval")


def build_tools(audit: Rows, decisions: Rows) -> dict[str, Any]:
    """Success = succeeded / (succeeded + failed); pending and rejected calls never ran.

    The two sources overlap (an approved call may appear in both), so they are not added up.
    """
    per_tool: dict[str, dict[str, int]] = {}
    for row in audit:
        counts = per_tool.setdefault(row["tool_name"], dict.fromkeys(_AUDIT_STATUSES, 0))
        counts[row["status"]] += _int(row["total"])
    totals = {s: sum(c[s] for c in per_tool.values()) for s in _AUDIT_STATUSES}

    human = {"approved_completed": 0, "approved_failed": 0, "approved_processing": 0, "rejected": 0}
    for row in decisions:
        key = "rejected" if row["decision"] == "rejected" else f"approved_{row['status']}"
        human[key] += _int(row["total"])

    return {
        "audit_log": {
            **totals,
            "success_rate": _rate(totals["executed"], totals["failed"]),
            "by_tool": [
                {
                    "tool_name": name,
                    **counts,
                    "success_rate": _rate(counts["executed"], counts["failed"]),
                }
                for name, counts in sorted(per_tool.items())
            ],
        },
        "human_decisions": {
            **human,
            "success_rate": _rate(human["approved_completed"], human["approved_failed"]),
        },
    }
