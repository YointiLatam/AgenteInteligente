"""Turno de chat web compartido por ``/chat/ws`` y ``/chat/stream``.

El turno completo pasa por ``ConversationService`` (guard, persistencia, memoria, idempotencia y
HITL). Como el guard de salida necesita la respuesta entera, se trocea solo después.
"""

import asyncio
import logging
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from app.chat.streaming import chunk_text
from app.conversations.repository import ConversationPersistenceError, IdempotencyConflictError
from app.conversations.service import (
    InputBlockedError,
    PendingApprovalResult,
    ThreadPausedError,
    TurnIdempotencyConflictError,
    TurnRecoveryRequiredError,
    UserTurnRequest,
)
from app.conversations.wiring import ServiceNotConfigured, ServiceOpener

logger = logging.getLogger(__name__)

GENERIC_ERROR = "No se pudo generar la respuesta"
NOT_CONFIGURED = "Servicio de conversación no configurado"


class PromptIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    # Sin ":" para que "<cliente>:<conversación>" no sea ambiguo entre clientes.
    conversation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,128}$")


class ChatError(Exception):
    """A failed turn with the HTTP status that describes it and a public message."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _process(opener: ServiceOpener, request: UserTurnRequest) -> list[dict[str, Any]]:
    with opener() as service:
        result = service.process_user_turn(request)
    if isinstance(result, PendingApprovalResult):
        return [
            {
                "type": "approval_required",
                "thread_id": str(result.thread.id),
                "turn_id": str(result.turn_id),
                "call_id": result.tool_call["call_id"],
                "tool_name": result.tool_call["tool_name"],
                "parameters": result.tool_call["arguments"],
                "status": "pending_approval",
            }
        ]
    return [{"type": "token", "text": chunk} for chunk in chunk_text(result.message.content)]


async def run_turn(
    opener: ServiceOpener, client: str, body: PromptIn, default_conversation_id: str
) -> list[dict[str, Any]]:
    """Run one turn and return its frames, ending in ``done``; raises ``ChatError``."""
    conversation_id = body.conversation_id or default_conversation_id
    request_id = body.request_id or str(uuid4())
    request = UserTurnRequest(
        channel="web_widget",
        # El cliente autenticado forma parte de la identidad: nadie alcanza hilos ajenos.
        external_conversation_id=f"{client}:{conversation_id}",
        request_id=request_id,
        content=body.prompt,
    )
    try:
        frames = await asyncio.to_thread(_process, opener, request)
    except ServiceNotConfigured as error:
        logger.error("Chat sin configurar: %s", type(error.__cause__).__name__)
        raise ChatError(503, NOT_CONFIGURED) from error
    except InputBlockedError as error:
        raise ChatError(422, str(error)) from error
    except ThreadPausedError as error:
        raise ChatError(409, "Hay una acción pendiente de aprobación") from error
    except (TurnIdempotencyConflictError, IdempotencyConflictError) as error:
        raise ChatError(409, "El request_id ya se usó con otro mensaje") from error
    except TurnRecoveryRequiredError as error:
        logger.exception("Turno sin recuperar")
        raise ChatError(409, "La conversación no puede continuar; inicia una nueva") from error
    except ConversationPersistenceError as error:
        logger.exception("Falló la persistencia del chat")
        raise ChatError(503, "No se pudo guardar la conversación") from error
    except Exception as error:
        logger.exception("Falló el turno de chat")
        raise ChatError(500, GENERIC_ERROR) from error
    done = {"type": "done", "conversation_id": conversation_id, "request_id": request_id}
    return [*frames, done]
