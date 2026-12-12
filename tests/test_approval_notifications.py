"""Instant approval notices: resume after a reload, and decisions reaching open chats."""

import json
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.admin.repository import get_admin_store_opener
from app.auth.security import create_access_token, hash_api_key
from app.auth.settings import get_auth_settings
from app.chat.notifier import ApprovalNotifier, decision_frame, get_approval_notifier
from app.conversations.repository import ConversationPersistenceError
from app.conversations.wiring import ServiceNotConfigured, get_conversation_service_opener
from app.main import app

THREAD = uuid4()
TURN = uuid4()
PENDING = {
    "turn_id": str(TURN),
    "call_id": "call-1",
    "tool_name": "calendar_create_event",
    "parameters": {"summary": "Visita", "start": "2026-12-14T10:00:00"},
}


class FakeService:
    def __init__(self, pending=None, decided=None, error=None):
        self.pending = pending
        self.decided = decided
        self.error = error
        self.requests = []

    def read_pending_approval(self, thread_id):
        if self.error is not None:
            raise self.error
        return self.pending if thread_id == THREAD else None

    def read_tool_decision(self, thread_id, call_id):
        return self.decided if (thread_id, call_id) == (THREAD, "call-1") else None

    def decide_tool_call(self, request):
        self.requests.append(request)
        self.pending = None
        return SimpleNamespace(
            execution=SimpleNamespace(call_id=request.call_id, decision=request.decision)
        )


class Users:
    def __init__(self, roles):
        self.roles = roles

    def get_user_by_external_id(self, external_id):
        role = self.roles.get(external_id)
        if role is None:
            return None
        return {"id": uuid4(), "external_id": external_id, "email": None, "role": role}


def install(service=None, *, not_configured=False, roles=None):
    @contextmanager
    def opener():
        if not_configured:
            raise ServiceNotConfigured("falta DATABASE_URL")
        yield service

    @contextmanager
    def users():
        yield Users(roles or {"operador": "operator"})

    app.dependency_overrides[get_conversation_service_opener] = lambda: opener
    app.dependency_overrides[get_admin_store_opener] = lambda: users


@pytest.fixture
def notifier():
    hub = ApprovalNotifier()
    app.dependency_overrides[get_approval_notifier] = lambda: hub
    return hub


@pytest.fixture
def client(monkeypatch, notifier):
    monkeypatch.setenv("AUTH_JWT_SECRET", "s" * 40)
    monkeypatch.setenv("AUTH_API_KEYS", json.dumps({"visitante": hash_api_key("k")}))
    get_auth_settings.cache_clear()

    async def echo_turn(opener, client, body, conversation_id):
        # A round trip that needs no agent: the same frames the old echo streamer produced.
        return [{"type": "token", "text": body.prompt}, {"type": "done"}]

    monkeypatch.setattr("app.api.routes.chat.run_turn", echo_turn)
    # One portal for HTTP and WebSocket calls: a decision taken through HTTP can then write to
    # a socket opened by the same test, as it happens in a real server.
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    get_auth_settings.cache_clear()


def ws_url(user="visitante"):
    return "/chat/ws?token=" + create_access_token(user, get_auth_settings())


def next_frame(ws):
    """The next frame, or the echo of a probe if nothing was queued: a missing notice fails
    the assertion instead of blocking the test forever."""
    ws.send_json({"prompt": "sonda"})
    frame = ws.receive_json()
    if frame != {"type": "token", "text": "sonda"}:
        assert ws.receive_json() == {"type": "token", "text": "sonda"}
        assert ws.receive_json() == {"type": "done"}
    return frame


def bearer(user):
    return {"Authorization": "Bearer " + create_access_token(user, get_auth_settings())}


def approval(decision="approved"):
    return {
        "type": "approval",
        "thread_id": str(THREAD),
        "turn_id": str(TURN),
        "call_id": "call-1",
        "tool_name": "calendar_create_event",
        "decision": decision,
    }


# ---- hub ----------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_hub_delivers_to_every_socket_of_the_thread_only():
    hub = ApprovalNotifier()
    received = {"a": [], "b": [], "other": []}

    async def make(name, frame):
        received[name].append(frame)

    def sender(name):
        async def send(frame):
            await make(name, frame)

        return send

    send_a, send_b = sender("a"), sender("b")
    hub.subscribe(THREAD, send_a)
    hub.subscribe(THREAD, send_b)
    hub.subscribe(uuid4(), sender("other"))

    assert await hub.publish(THREAD, {"n": 1}) == 2
    assert await hub.publish(THREAD, {"n": 2}, exclude=send_a) == 1
    assert received == {"a": [{"n": 1}], "b": [{"n": 1}, {"n": 2}], "other": []}


@pytest.mark.anyio
async def test_hub_drops_closed_sockets_and_unsubscribes():
    hub = ApprovalNotifier()
    delivered = []

    async def closed(frame):
        raise RuntimeError("socket cerrado")

    async def alive(frame):
        delivered.append(frame)

    hub.subscribe(THREAD, closed)
    unsubscribe = hub.subscribe(THREAD, alive)

    assert await hub.publish(THREAD, {"n": 1}) == 1
    assert hub.subscribers(THREAD) == 1
    unsubscribe()
    unsubscribe()  # twice is harmless
    assert hub.subscribers(THREAD) == 0
    assert await hub.publish(THREAD, {"n": 2}) == 0


def test_decision_frame_says_who_decided():
    frame = decision_frame(THREAD, {"call_id": "c", "status": "rejected"}, "panel")

    assert frame == {
        "type": "approval_result",
        "call_id": "c",
        "status": "rejected",
        "thread_id": str(THREAD),
        "decided_by": "panel",
    }


# ---- resume after a reload ----------------------------------------------------------------


def test_resume_sends_the_pending_approval_again(client, notifier):
    install(FakeService(pending=PENDING))

    with client.websocket_connect(ws_url()) as ws:
        ws.send_json({"type": "resume", "thread_id": str(THREAD), "call_id": "call-1"})
        assert ws.receive_json() == {
            "type": "approval_required",
            "thread_id": str(THREAD),
            **PENDING,
            "status": "pending_approval",
        }
        assert notifier.subscribers(THREAD) == 1
    assert notifier.subscribers(THREAD) == 0  # closing the socket unsubscribes it


@pytest.mark.parametrize("status", ["executed", "rejected", "failed"])
def test_resume_reports_a_decision_taken_while_away(client, status):
    install(FakeService(decided={"call_id": "call-1", "status": status}))

    with client.websocket_connect(ws_url()) as ws:
        ws.send_json({"type": "resume", "thread_id": str(THREAD), "call_id": "call-1"})
        assert ws.receive_json() == {
            "type": "approval_result",
            "call_id": "call-1",
            "status": status,
            "thread_id": str(THREAD),
            "resolved_earlier": True,
        }


def test_resume_without_anything_pending(client):
    install(FakeService())

    with client.websocket_connect(ws_url()) as ws:
        ws.send_json({"type": "resume", "thread_id": str(THREAD)})
        assert ws.receive_json() == {
            "type": "resumed",
            "thread_id": str(THREAD),
            "pending": False,
        }


@pytest.mark.parametrize(
    ("service", "frame", "status"),
    [
        (FakeService(), {"type": "resume", "thread_id": "no-es-uuid"}, 422),
        (
            FakeService(error=ConversationPersistenceError("No se encontró la conversación")),
            {"type": "resume", "thread_id": str(THREAD)},
            404,
        ),
        (
            FakeService(error=RuntimeError("postgres://u:secreto@h/db")),
            {"type": "resume", "thread_id": str(THREAD)},
            500,
        ),
    ],
)
def test_resume_errors_keep_the_socket_open(client, notifier, service, frame, status):
    install(service)

    with client.websocket_connect(ws_url()) as ws:
        ws.send_json(frame)
        error = ws.receive_json()
        assert (error["type"], error["status"]) == ("error", status)
        assert "secreto" not in json.dumps(error)
        assert notifier.subscribers(THREAD) == 0
        ws.send_json({"prompt": "hola"})
        assert ws.receive_json() == {"type": "token", "text": "hola"}


def test_resume_when_the_service_is_not_configured(client):
    install(not_configured=True)

    with client.websocket_connect(ws_url()) as ws:
        ws.send_json({"type": "resume", "thread_id": str(THREAD)})
        assert ws.receive_json()["status"] == 503


def test_a_socket_follows_only_its_latest_conversation(client, notifier):
    install(FakeService())
    other = uuid4()

    with client.websocket_connect(ws_url()) as ws:
        ws.send_json({"type": "resume", "thread_id": str(THREAD)})
        ws.receive_json()
        ws.send_json({"type": "resume", "thread_id": str(other)})
        ws.receive_json()
        assert (notifier.subscribers(THREAD), notifier.subscribers(other)) == (0, 1)


# ---- instant notice of decisions ----------------------------------------------------------


def test_panel_decision_reaches_the_open_chat_at_once(client):
    service = FakeService(pending=PENDING)
    install(service)

    with client.websocket_connect(ws_url()) as visitor:
        visitor.send_json({"type": "resume", "thread_id": str(THREAD), "call_id": "call-1"})
        assert visitor.receive_json()["type"] == "approval_required"

        response = client.post(
            "/admin/approvals/call-1/decision",
            json={
                "thread_id": str(THREAD),
                "turn_id": str(TURN),
                "tool_name": "calendar_create_event",
                "decision": "rejected",
            },
            headers=bearer("operador"),
        )

        assert response.status_code == 200
        assert next_frame(visitor) == {
            "type": "approval_result",
            "call_id": "call-1",
            "status": "rejected",
            "thread_id": str(THREAD),
            "decided_by": "panel",
        }
    assert service.requests[0].approved_by == "operador"


def test_chat_decision_reaches_other_chats_but_not_twice_the_one_that_decided(client):
    install(FakeService(pending=PENDING))

    with (
        client.websocket_connect(ws_url()) as visitor,
        client.websocket_connect(ws_url("operador")) as operator,
    ):
        for ws in (visitor, operator):
            ws.send_json({"type": "resume", "thread_id": str(THREAD)})
            assert ws.receive_json()["type"] == "approval_required"

        operator.send_json(approval())

        assert operator.receive_json() == {
            "type": "approval_result",
            "call_id": "call-1",
            "status": "executed",
        }
        assert next_frame(visitor)["decided_by"] == "chat"
        operator.send_json({"prompt": "siguiente"})  # nothing else was queued for it
        assert operator.receive_json() == {"type": "token", "text": "siguiente"}


def test_http_approval_also_notifies_the_open_chat(client):
    install(FakeService(pending=PENDING), roles={"operador": "admin"})

    with client.websocket_connect(ws_url()) as visitor:
        visitor.send_json({"type": "resume", "thread_id": str(THREAD)})
        visitor.receive_json()
        body = {k: v for k, v in approval().items() if k != "type"}

        response = client.post("/chat/approval", json=body, headers=bearer("operador"))

        assert response.status_code == 200
        assert next_frame(visitor)["status"] == "executed"


def test_failed_decision_notifies_nobody(client, notifier):
    install(FakeService(pending=PENDING), roles={})  # nobody may approve

    with client.websocket_connect(ws_url()) as visitor:
        visitor.send_json({"type": "resume", "thread_id": str(THREAD)})
        visitor.receive_json()
        visitor.send_json(approval())
        assert visitor.receive_json()["status"] == 403
        visitor.send_json({"prompt": "hola"})
        assert visitor.receive_json() == {"type": "token", "text": "hola"}


# ---- ConversationService.read_tool_decision -----------------------------------------------


@pytest.mark.parametrize(
    ("decision", "status", "expected"),
    [
        ("rejected", "completed", "rejected"),
        ("approved", "completed", "executed"),
        ("approved", "failed", "failed"),
        ("approved", "processing", None),
    ],
)
def test_read_tool_decision_maps_the_stored_execution(decision, status, expected):
    from app.conversations.service import ConversationService

    execution = SimpleNamespace(call_id="call-1", decision=decision, status=status)
    repository = SimpleNamespace(
        get_tool_execution=lambda thread_id, call_id: execution if call_id == "call-1" else None
    )
    service = ConversationService(repository, checkpointer=None)

    result = service.read_tool_decision(THREAD, "call-1")

    assert (result or {}).get("status") == expected
    assert service.read_tool_decision(THREAD, "otra") is None


def test_a_chat_that_received_approval_required_in_a_turn_hears_the_panel(client, monkeypatch):
    service = FakeService(pending=PENDING)
    install(service)

    async def turn(opener, client_name, body, conversation_id):
        if body.prompt == "sonda":  # the probe of next_frame: a plain echo
            return [{"type": "token", "text": "sonda"}, {"type": "done"}]
        return [{"type": "approval_required", "thread_id": str(THREAD), **PENDING}]

    monkeypatch.setattr("app.api.routes.chat.run_turn", turn)

    with client.websocket_connect(ws_url()) as visitor:
        visitor.send_json({"prompt": "agenda una visita"})  # no resume frame is ever sent
        assert visitor.receive_json()["type"] == "approval_required"

        response = client.post(
            "/admin/approvals/call-1/decision",
            json={
                "thread_id": str(THREAD),
                "turn_id": str(TURN),
                "tool_name": "calendar_create_event",
                "decision": "rejected",
            },
            headers=bearer("operador"),
        )

        assert response.status_code == 200
        assert next_frame(visitor)["decided_by"] == "panel"
