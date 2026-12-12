import json
from typing import Annotated
from uuid import UUID, uuid4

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
from pydantic import ValidationError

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
from app.chat.turns import ChatError, PromptIn, run_turn
from app.conversations.wiring import ServiceOpener, get_conversation_service_opener

router = APIRouter(prefix="/chat", tags=["chat"])

Opener = Annotated[ServiceOpener, Depends(get_conversation_service_opener)]
Notifier = Annotated[ApprovalNotifier, Depends(get_approval_notifier)]


def _sse(event: str, data: dict) -> str:
    # El JSON escapa los saltos de línea, que de otro modo romperían el framing de SSE
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/stream")
async def stream_sse(
    body: PromptIn,
    settings: Settings,
    opener: Opener,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """Alternativa SSE para clientes sin WebSocket (POST + fetch con lectura en streaming).

    Sin ``conversation_id`` cada petición abre una conversación nueva; el evento ``done`` lo
    devuelve para continuarla."""
    client = resolve_client(settings, authorization=authorization, api_key=x_api_key)
    if client is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciales inválidas o ausentes")
    try:
        frames = await run_turn(opener, client, body, str(uuid4()))
    except ChatError as error:
        if error.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            raise HTTPException(error.status_code, error.message) from error
        frames = [{"type": "error", "message": error.message, "status": error.status_code}]

    def events():
        for frame in frames:
            kind = frame["type"]
            # `approval_required` conserva su `type`: el widget valida el frame completo.
            data = frame if kind == "approval_required" else {
                k: v for k, v in frame.items() if k != "type"
            }
            yield _sse(kind, data)

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


@router.websocket("/ws")
async def chat_ws(
    websocket: WebSocket,
    settings: Settings,
    opener: Opener,
    admin_opener: Annotated[AdminStoreOpener, Depends(get_admin_store_opener)],
    notifier: Notifier,
) -> None:
    """Chat bidireccional: {"prompt": "..."} -> token/approval_required/done/error;
    {"type": "approval", ...} -> approval_result (o error); {"type": "resume", "thread_id": ...}
    -> la aprobación pendiente otra vez, cómo terminó, o ``resumed``, y suscribe el socket a los
    avisos de esa conversación. Un frame inválido nunca cierra el socket. Sin
    ``conversation_id``, la conexión mantiene una conversación propia."""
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
    connection_conversation = str(uuid4())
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
                        {
                            "type": "error",
                            "message": error.message,
                            "status": error.status_code,
                            **error.body(),
                        }
                    )
                    continue
                await send(result)
                thread_id = parse_approval(frame).thread_id
                await notifier.publish(
                    thread_id, decision_frame(thread_id, result, "chat"), exclude=send
                )
                continue
            try:
                body = PromptIn.model_validate_json(raw)
            except ValidationError:
                await websocket.send_json(
                    {"type": "error", "message": 'Se espera {"prompt": "..."}'}
                )
                continue
            try:
                frames = await run_turn(opener, client, body, connection_conversation)
            except ChatError as error:
                frames = [
                    {"type": "error", "message": error.message, "status": error.status_code}
                ]
            for reply in frames:
                if reply.get("type") == "approval_required":
                    # Subscribe before sending, so a decision taken right away is not missed.
                    if unsubscribe is not None:
                        unsubscribe()
                    unsubscribe = notifier.subscribe(UUID(reply["thread_id"]), send)
                await websocket.send_json(reply)
    except WebSocketDisconnect:
        return
    finally:
        if unsubscribe is not None:
            unsubscribe()
