"""Adapta el catálogo `app/tools` (BaseTool, async, auditado) al registro del grafo del agente.

El grafo es síncrono y se ejecuta en un hilo de trabajo, así que cada llamada usa `asyncio.run`.
"""

import asyncio
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.agent.tools import AgentTool, ToolEffect, ToolRegistry, current_tool_context
from app.tools.audit import AuditEntry, AuditSink, ToolStatus
from app.tools.base import BaseTool
from app.tools.registry import ToolRegistry as ToolCatalog

logger = logging.getLogger(__name__)

# Traduce el nombre de cliente que aprueba al UUID de `users` que guarda la auditoría.
ApproverResolver = Callable[[str], UUID | None]


def _effect(tool: BaseTool) -> ToolEffect:
    if not tool.critical:
        return ToolEffect.READ
    return ToolEffect.EXTERNAL_WRITE if tool.provider else ToolEffect.DATABASE_WRITE


def _adapt(tool: BaseTool, audit: AuditSink, resolve_approver: ApproverResolver) -> AgentTool:
    def approver_id(client: str | None) -> UUID | None:
        return resolve_approver(client) if client is not None else None

    def run(arguments: dict[str, Any]) -> dict[str, Any]:
        context = current_tool_context()
        result = asyncio.run(
            tool.run(
                arguments,
                thread_id=context.thread_id,
                # Sin aprobador en el contexto, una herramienta crítica nunca se ejecuta.
                approved=context.approved_by is not None,
                approved_by=approver_id(context.approved_by),
            )
        )
        if result.status == ToolStatus.EXECUTED:
            return result.data or {}
        if result.error is None:
            return {
                "tool_error": {"code": "approval_required", "message": "Requiere aprobación"}
            }
        return {"tool_error": {"code": result.error.code, "message": result.error.message}}

    def on_pending(arguments: dict[str, Any]) -> None:
        # Sin aprobación, `run` valida y audita `pending_approval` sin ejecutar nada.
        asyncio.run(tool.run(arguments, thread_id=current_tool_context().thread_id))

    def on_rejected(arguments: dict[str, Any]) -> None:
        context = current_tool_context()
        try:
            audit.record(
                AuditEntry(
                    tool.name,
                    ToolStatus.REJECTED,
                    arguments,
                    thread_id=context.thread_id,
                    approved_by=approver_id(context.approved_by),
                )
            )
        except Exception:
            logger.exception("No se pudo auditar el rechazo de %s", tool.name)

    return AgentTool(
        name=tool.name,
        effect=_effect(tool),
        handler=run,
        declaration=tool.declaration(),
        on_pending=on_pending if tool.critical else None,
        on_rejected=on_rejected if tool.critical else None,
    )


def build_agent_registry(
    catalog: ToolCatalog, *, audit: AuditSink, resolve_approver: ApproverResolver
) -> ToolRegistry:
    return ToolRegistry(
        {tool.name: _adapt(tool, audit, resolve_approver) for tool in catalog.tools()}
    )
