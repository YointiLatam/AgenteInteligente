"""Trazas de las llamadas al modelo y a herramientas. Nunca llevan prompts ni datos personales."""

from collections.abc import Callable
from typing import Any

from app.observability.tracing import span

_TOKEN_KEYS = ("input_tokens", "output_tokens", "total_tokens")
# Lo único que se guarda de cada llamada para las métricas: nada de texto ni trazas.
_USAGE_KEYS = (
    "provider",
    "model",
    "requested_model",
    "thinking_tokens",
    "latency_ms",
    *_TOKEN_KEYS,
)


def _usage_entries(payload: object) -> list[dict[str, Any]]:
    """Una entrada por llamada al modelo; un payload de fallback trae una por intento."""
    if not isinstance(payload, dict):
        return []
    return [
        {key: item[key] for key in _USAGE_KEYS if item.get(key) is not None}
        for item in payload.get("attempts") or [payload]
        if isinstance(item.get("model"), str)
    ]


def traced_generate(
    operation: str, call: Callable[[], Any], usage: list[dict[str, Any]] | None = None
) -> Any:
    """Ejecuta una llamada al modelo dentro de un span con modelo y consumo de tokens.

    Agrega a ``usage`` el consumo de la llamada, también si el proveedor falló y lo informa."""
    with span("llm.generate", **{"llm.operation": operation}) as current:
        try:
            result = call()
        except Exception as error:
            if usage is not None:
                usage.extend(_usage_entries(getattr(error, "raw_payload", None)))
            raise
        payload = getattr(result, "raw_payload", None) or {}
        if usage is not None:
            usage.extend(_usage_entries(payload))
        if isinstance(payload.get("model"), str):
            current.set_attribute("llm.model", payload["model"])
        for key in _TOKEN_KEYS:
            if isinstance(payload.get(key), int):
                current.set_attribute(f"llm.{key}", payload[key])
        return result


def usage_update(state: Any, calls: list[dict[str, Any]]) -> dict[str, Any]:
    """Actualización de estado que acumula las llamadas del turno en curso."""
    return {"turn_usage": [*state.get("turn_usage", []), *calls]} if calls else {}


def traced_tool(name: str, effect: str, call: Callable[[], dict]) -> dict:
    """Ejecuta una herramienta dentro de un span con su nombre, efecto y resultado."""
    with span("tool.execute", **{"tool.name": name, "tool.effect": effect}) as current:
        result = call()
        failed = isinstance(result, dict) and "tool_error" in result
        current.set_attribute("tool.status", "failed" if failed else "executed")
        return result
