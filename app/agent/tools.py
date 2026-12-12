"""Registro explícito y política fail-closed para herramientas del agente."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID


class ToolEffect(StrEnum):
    READ = "read"
    EXTERNAL_WRITE = "external_write"
    DATABASE_WRITE = "database_write"


ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class AgentTool:
    name: str
    effect: ToolEffect
    handler: ToolHandler
    # Declaración de función para el modelo; sin ella la herramienta no se le ofrece.
    declaration: dict[str, Any] | None = None
    # Ganchos de auditoría para llamadas críticas que no (o todavía no) se ejecutan.
    on_pending: Callable[[dict[str, Any]], None] | None = None
    on_rejected: Callable[[dict[str, Any]], None] | None = None


@dataclass(frozen=True)
class ToolContext:
    """Datos de la conversación que acompañan a una ejecución, fuera de sus argumentos."""

    thread_id: UUID | None = None
    # Solo lo fija ConversationService al reanudar una llamada aprobada.
    approved_by: str | None = None


_TOOL_CONTEXT: ContextVar[ToolContext | None] = ContextVar("tool_context", default=None)


@contextmanager
def tool_context(
    *, thread_id: UUID | None = None, approved_by: str | None = None
) -> Iterator[None]:
    token = _TOOL_CONTEXT.set(ToolContext(thread_id, approved_by))
    try:
        yield
    finally:
        _TOOL_CONTEXT.reset(token)


def current_tool_context() -> ToolContext:
    return _TOOL_CONTEXT.get() or ToolContext()


class UnknownToolError(RuntimeError):
    """La llamada no corresponde a una herramienta registrada."""


class ToolRegistry:
    """Registro inmutable; una herramienta desconocida siempre requiere aprobación."""

    def __init__(self, tools: Mapping[str, AgentTool] | None = None) -> None:
        self._tools = dict(tools or {})
        if any(name != tool.name for name, tool in self._tools.items()):
            raise ValueError("La clave del registro debe coincidir con el nombre de la herramienta")

    def get(self, name: str) -> AgentTool | None:
        return self._tools.get(name)

    def declarations(self) -> list[dict[str, Any]]:
        return [tool.declaration for tool in self._tools.values() if tool.declaration]

    def requires_approval(self, name: str) -> bool:
        tool = self.get(name)
        return tool is None or tool.effect != ToolEffect.READ

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        tool = self.get(name)
        if tool is None:
            raise UnknownToolError(f"Herramienta no registrada: {name}")
        return tool.handler(arguments)


EMPTY_TOOL_REGISTRY = ToolRegistry()
