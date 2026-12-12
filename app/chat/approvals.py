"""Shared HITL approval logic for ``POST /chat/approval`` and the WebSocket ``approval`` frame.

The approver is always the authenticated client, never a value from the payload. The
``ConversationService`` is synchronous (psycopg + LangGraph), so it runs in a worker thread.
"""

import asyncio
import logging
from typing import Any, Literal
from uuid import UUID, uuid5

from pydantic import BaseModel, Field, ValidationError

from app.admin.rbac import PANEL_ROLES, load_user
from app.admin.repository import AdminStoreError, AdminStoreOpener
from app.conversations.repository import ConversationPersistenceError
from app.conversations.service import (
    ThreadPausedError,
    ToolDecisionConflictError,
    ToolDecisionOutOfOrderError,
    ToolDecisionRequest,
    ToolExecutionFailedError,
    ToolExecutionUncertainError,
)
from app.conversations.wiring import ServiceNotConfigured, ServiceOpener

logger = logging.getLogger(__name__)

# Message raised by ConversationRepository.get_thread for an unknown thread.
_THREAD_NOT_FOUND = "No se encontró la conversación"
_DECISION_NAMESPACE = UUID("6f1d3c52-8a0e-4b57-9c1a-2d7e5b0a4f31")


class ApprovalIn(BaseModel):
    """Client message. Unknown fields (e.g. ``approved_by``) are ignored on purpose."""

    thread_id: UUID
    turn_id: UUID
    call_id: str = Field(min_length=1, max_length=200)
    tool_name: str = Field(min_length=1, max_length=200)
    decision: Literal["approved", "rejected"]
    reason: str | None = Field(default=None, max_length=1000)
    decision_id: str | None = Field(default=None, min_length=1, max_length=200)


class ResumeIn(BaseModel):
    """A widget that (re)connects asks for the state of its conversation."""

    thread_id: UUID
    call_id: str | None = Field(default=None, min_length=1, max_length=200)


class ApprovalError(Exception):
    """A failed approval with the HTTP status that describes it and a public message."""

    def __init__(self, status_code: int, message: str, answer: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.answer = answer  # explicación del agente sobre una acción fallida

    def body(self) -> dict[str, Any]:
        """Campos públicos adicionales de la respuesta de error."""
        return {"answer": self.answer} if self.answer else {}


def parse_approval(data: Any) -> ApprovalIn:
    try:
        return ApprovalIn.model_validate(data)
    except ValidationError as error:
        raise ApprovalError(422, "Decisión de aprobación no válida") from error


def _decision_id(payload: ApprovalIn) -> str:
    if payload.decision_id:
        return payload.decision_id
    # Deterministic: a repeated decision for the same call maps to the same row (idempotent).
    return str(
        uuid5(_DECISION_NAMESPACE, f"{payload.thread_id}:{payload.call_id}:{payload.decision}")
    )


def _decide(opener: ServiceOpener, request: ToolDecisionRequest) -> dict[str, Any]:
    with opener() as service:
        result = service.decide_tool_call(request)
    status = "executed" if result.execution.decision == "approved" else "rejected"
    frame = {"type": "approval_result", "call_id": result.execution.call_id, "status": status}
    answer = getattr(result, "answer", None)
    if answer:
        frame["message"] = answer  # ya validada por el guard de salida
    return frame


async def authorize_approver(admin_opener: AdminStoreOpener, client: str) -> None:
    """Only users whose database role is operator or admin may approve an action.

    Same rule as the admin panel: the role is read from ``users`` on every call, so revoking it
    takes effect immediately. A visitor's or an end user's API key can chat but never approve.
    """
    try:
        user = await asyncio.to_thread(load_user, admin_opener, client)
    except AdminStoreError as error:
        logger.exception("No se pudo resolver el rol de quien aprueba")
        raise ApprovalError(503, "Servicio de administración no disponible") from error
    if user is None or user.role not in PANEL_ROLES:
        raise ApprovalError(403, "No tienes permisos para aprobar acciones")


async def process_approval(opener: ServiceOpener, client: str, data: Any) -> dict[str, Any]:
    """Validate, resume the graph and return an ``approval_result`` frame or raise ApprovalError."""
    payload = parse_approval(data)
    request = ToolDecisionRequest(
        decision_id=_decision_id(payload),
        thread_id=payload.thread_id,
        turn_id=payload.turn_id,
        call_id=payload.call_id,
        tool_name=payload.tool_name,
        decision=payload.decision,
        approved_by=client,
        reason=payload.reason,
    )
    try:
        return await asyncio.to_thread(_decide, opener, request)
    except ServiceNotConfigured as error:
        raise ApprovalError(503, "Servicio de conversación no configurado") from error
    except ValueError as error:
        raise ApprovalError(422, "Decisión de aprobación no válida") from error
    except (ToolDecisionConflictError, ToolDecisionOutOfOrderError, ThreadPausedError) as error:
        raise ApprovalError(409, "La acción ya no está pendiente o tiene otra decisión") from error
    except ToolExecutionUncertainError as error:
        raise ApprovalError(409, "La ejecución no pudo confirmarse; no se repetirá") from error
    except ToolExecutionFailedError as error:
        raise ApprovalError(502, "La ejecución de la acción falló", error.answer) from error
    except ConversationPersistenceError as error:
        if str(error) == _THREAD_NOT_FOUND:
            raise ApprovalError(404, "No se encontró la conversación") from error
        logger.exception("Falló la persistencia al registrar la aprobación")
        raise ApprovalError(503, "No se pudo registrar la decisión") from error
    except Exception as error:
        logger.exception("Falló la aprobación")
        raise ApprovalError(500, "No se pudo procesar la decisión") from error


def _resume_frame(opener: ServiceOpener, payload: ResumeIn) -> dict[str, Any]:
    thread = str(payload.thread_id)
    with opener() as service:
        pending = service.read_pending_approval(payload.thread_id)
        if pending is not None:
            return {
                "type": "approval_required",
                "thread_id": thread,
                **pending,
                "status": "pending_approval",
            }
        if payload.call_id is not None:
            decided = service.read_tool_decision(payload.thread_id, payload.call_id)
            if decided is not None:
                return {
                    "type": "approval_result",
                    **decided,
                    "thread_id": thread,
                    "resolved_earlier": True,
                }
    return {"type": "resumed", "thread_id": thread, "pending": False}


async def process_resume(opener: ServiceOpener, data: Any) -> tuple[UUID, dict[str, Any]]:
    """Return ``(thread_id, frame)``: the pending approval again, how it ended, or nothing.

    Any authenticated client may resume: a visitor sees its action as pending, but approving
    still requires an operator or admin (``authorize_approver``). The thread id is a random
    UUID known only to the chat that received it.
    """
    try:
        payload = ResumeIn.model_validate(data)
    except ValidationError as error:
        raise ApprovalError(422, "Conversación no válida") from error
    try:
        return payload.thread_id, await asyncio.to_thread(_resume_frame, opener, payload)
    except ServiceNotConfigured as error:
        raise ApprovalError(503, "Servicio de conversación no configurado") from error
    except ConversationPersistenceError as error:
        if str(error) == _THREAD_NOT_FOUND:
            raise ApprovalError(404, "No se encontró la conversación") from error
        logger.exception("Falló la lectura de la conversación al reanudar")
        raise ApprovalError(503, "No se pudo leer la conversación") from error
    except Exception as error:
        logger.exception("Falló la reanudación de la conversación")
        raise ApprovalError(500, "No se pudo leer la conversación") from error
