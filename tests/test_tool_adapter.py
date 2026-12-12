from datetime import UTC, datetime
from uuid import uuid4

from app.agent.tools import ToolEffect, tool_context
from app.integrations.settings import IntegrationsSettings
from app.tools.agent_adapter import build_agent_registry
from app.tools.audit import InMemoryAuditSink, ToolStatus
from app.tools.registry import build_default_registry

APPROVER_ID = uuid4()


class Orders:
    def get(self, order_number):
        if order_number != "ORD-1001":
            return None
        return {
            "order_number": order_number,
            "status": "failed",  # a business status must not be read as a tool failure
            "total": "59.90",
            "updated_at": datetime(2026, 1, 1, tzinfo=UTC),
        }


def _registry():
    audit = InMemoryAuditSink()
    catalog = build_default_registry(
        audit=audit,
        settings=IntegrationsSettings(_env_file=None, enabled_providers="meta,whatsapp,x"),
        orders_repository=Orders(),
    )
    return build_agent_registry(catalog, audit=audit, resolve_approver=lambda _: APPROVER_ID), audit


def test_effect_comes_from_basetool_critical_and_unknown_stays_fail_closed():
    registry, _ = _registry()

    assert registry.get("get_order_status").effect == ToolEffect.READ
    assert registry.requires_approval("get_order_status") is False
    for name in ("whatsapp_send_message", "x_publish_post", "meta_publish_page_post"):
        assert registry.requires_approval(name) is True
        assert registry.get(name).effect != ToolEffect.READ
    assert registry.get("no_existe") is None
    assert registry.requires_approval("no_existe") is True
    assert {d["name"] for d in registry.declarations()} >= {
        "get_order_status",
        "whatsapp_send_message",
    }


def test_read_tool_runs_and_is_audited_with_its_thread():
    registry, audit = _registry()
    thread_id = uuid4()

    with tool_context(thread_id=thread_id):
        result = registry.execute("get_order_status", {"order_number": "ORD-1001"})

    assert result["status"] == "failed" and "tool_error" not in result
    [entry] = audit.entries
    assert (entry.status, entry.thread_id) == (ToolStatus.EXECUTED, thread_id)


def test_tool_failure_is_returned_as_tool_error_and_audited():
    registry, audit = _registry()

    result = registry.execute("get_order_status", {"order_number": "ORD-9"})

    assert result["tool_error"]["code"] == "not_found"
    assert audit.entries[-1].status == ToolStatus.FAILED


def test_critical_tool_never_runs_without_an_approver_in_context():
    registry, audit = _registry()

    result = registry.execute("whatsapp_send_message", {"to": "5215512345678", "body": "hola"})

    assert result["tool_error"]["code"] == "approval_required"
    assert [e.status for e in audit.entries] == [ToolStatus.PENDING_APPROVAL]


def test_approved_critical_tool_is_audited_with_the_approver():
    registry, audit = _registry()

    with tool_context(thread_id=uuid4(), approved_by="demo"):
        # Invalid on purpose: no network, but the audited attempt is the approved one.
        result = registry.execute("whatsapp_send_message", {"to": "5215512345678", "body": "x"})

    assert result["tool_error"]["code"] == "not_configured"
    [entry] = audit.entries
    assert (entry.status, entry.approved_by) == (ToolStatus.FAILED, APPROVER_ID)


def test_pending_and_rejected_calls_are_audited():
    registry, audit = _registry()
    tool = registry.get("x_publish_post")
    thread_id = uuid4()

    with tool_context(thread_id=thread_id):
        tool.on_pending({"text": "hola"})
    with tool_context(thread_id=thread_id, approved_by="demo"):
        tool.on_rejected({"text": "hola"})

    assert [(e.status, e.thread_id) for e in audit.entries] == [
        (ToolStatus.PENDING_APPROVAL, thread_id),
        (ToolStatus.REJECTED, thread_id),
    ]
    assert audit.entries[-1].approved_by == APPROVER_ID
