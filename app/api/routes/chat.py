import json
import logging
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from app.admin.repository import AdminStoreOpener, get_admin_store_opener
from app.auth.dependencies import Settings
from app.chat.approvals import (
    ApprovalError,
    authorize_approver,
    parse_approval,
    process_approval,
    process_resume,
)
from app.chat.auth import resolve_client
from app.chat.notifier import ApprovalNotifier, decision_frame, get_approval_notifier
from app.chat.streaming import TokenStreamer, get_streamer
from app.conversations.wiring import ServiceOpener, get_conversation_service_opener

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])

Streamer = Annotated[TokenStreamer, Depends(get_streamer)]
Notifier = Annotated[ApprovalNotifier, Depends(get_approval_notifier)]
GENERIC_ERROR = "No se pudo generar la respuesta"


class PromptIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)


def _sse(event: str, data: dict) -> str:
    # El JSON escapa los saltos de línea, que de otro modo romperían el framing de SSE
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/stream")
async def stream_sse(
    body: PromptIn,
    settings: Settings,
    streamer: Streamer,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """Alternativa SSE para clientes sin WebSocket (POST + fetch con lectura en streaming)."""
    if resolve_client(settings, authorization=authorization, api_key=x_api_key) is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas o ausentes")

    async def events():
        try:
            async for token in streamer.stream(body.prompt):
                yield _sse("token", {"text": token})
        except Exception:
            logger.exception("Falló el streaming SSE")
            yield _sse("error", {"message": GENERIC_ERROR})
            return
        yield _sse("done", {})

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


@router.websocket("/ws")
async def chat_ws(
    websocket: WebSocket,
    settings: Settings,
    streamer: Streamer,
    opener: Annotated[ServiceOpener, Depends(get_conversation_service_opener)],
    admin_opener: Annotated[AdminStoreOpener, Depends(get_admin_store_opener)],
    notifier: Notifier,
) -> None:
    """Chat bidireccional: {"prompt": "..."} -> token/done/error; {"type": "approval", ...}
    -> approval_result (o error); {"type": "resume", "thread_id": ...} -> la aprobación
    pendiente otra vez, cómo terminó, o ``resumed``, y suscribe el socket a los avisos de esa
    conversación. Un frame inválido nunca cierra el socket."""
    client = resolve_client(
        settings,
        authorization=websocket.headers.get("authorization"),
        api_key=websocket.headers.get("x-api-key"),
        token=websocket.query_params.get("token"),
    )
    if client is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await websocket.accept()
    send = websocket.send_json  # one stable callback: it identifies this socket in the hub
    unsubscribe = None
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                frame = json.loads(raw)
            except ValueError:
                frame = None
            if isinstance(frame, dict) and frame.get("type") == "resume":
                try:
                    thread_id, reply = await process_resume(opener, frame)
                except ApprovalError as error:
                    await send(
                        {"type": "error", "message": error.message, "status": error.status_code}
                    )
                    continue
                if unsubscribe is not None:
                    unsubscribe()  # a socket follows one conversation at a time
                unsubscribe = notifier.subscribe(thread_id, send)
                await send(reply)
                continue
            if isinstance(frame, dict) and frame.get("type") == "approval":
                try:
                    await authorize_approver(admin_opener, client)
                    result = await process_approval(opener, client, frame)
                except ApprovalError as error:
                    await send(
                        {"type": "error", "message": error.message, "status": error.status_code}
                    )
                    continue
                await send(result)
                thread_id = parse_approval(frame).thread_id
                await notifier.publish(
                    thread_id, decision_frame(thread_id, result, "chat"), exclude=send
                )
                continue
            try:
                prompt = PromptIn.model_validate_json(raw).prompt
            except ValidationError:
                await websocket.send_json(
                    {"type": "error", "message": 'Se espera {"prompt": "..."}'}
                )
                continue
            try:
                async for token in streamer.stream(prompt):
                    await websocket.send_json({"type": "token", "text": token})
            except WebSocketDisconnect:
                raise
            except Exception:
                logger.exception("Falló el streaming por WebSocket")
                await websocket.send_json({"type": "error", "message": GENERIC_ERROR})
                continue
            await websocket.send_json({"type": "done"})
    except WebSocketDisconnect:
        return
    finally:
        if unsubscribe is not None:
            unsubscribe()
