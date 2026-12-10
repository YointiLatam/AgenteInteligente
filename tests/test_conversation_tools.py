from uuid import uuid5

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.tools import AgentTool, ToolEffect, ToolRegistry, current_tool_context
from app.conversations.service import (
    ConversationService,
    PendingApprovalResult,
    ToolDecisionRequest,
    ToolExecutionFailedError,
    UserTurnRequest,
)
from app.integrations.gemini import GeminiResult
from app.llm.base import LLMToolResult, ToolCallRequest
from tests.test_conversation_service import MemoryRepository


class Client:
    def __init__(self, tool="publish"):
        self.tool = tool

    def generate(self, prompt):
        if prompt.startswith("Clasifica"):
            return GeminiResult("reasoning", {})
        return GeminiResult("Listo, ya quedó.", {"provider": "fake"})

    def generate_with_tools(self, prompt, declarations):
        return LLMToolResult("", {}, ToolCallRequest(self.tool, {"text": "hola"}))


def _setup(result=None, client=None):
    seen = {"calls": [], "pending": [], "rejected": []}

    def handler(arguments):
        seen["calls"].append(current_tool_context())
        return result or {"post_id": "1"}

    tool = AgentTool(
        "publish",
        ToolEffect.EXTERNAL_WRITE,
        handler,
        {"name": "publish", "description": "d", "parameters": {"type": "object"}},
        on_pending=lambda a: seen["pending"].append(current_tool_context()),
        on_rejected=lambda a: seen["rejected"].append(current_tool_context()),
    )
    repository = MemoryRepository()
    service = ConversationService(
        repository,
        InMemorySaver(),
        gemini_client=client or Client(),
        tool_registry=ToolRegistry({"publish": tool}),
    )
    request = UserTurnRequest("web_widget", "demo:c1", "req-1", "Publica hola")
    pending = service.process_user_turn(request)
    assert isinstance(pending, PendingApprovalResult)
    return service, repository, request, pending, seen


def _decision(pending, decision="approved"):
    return ToolDecisionRequest(
        decision_id="d-1",
        thread_id=pending.thread.id,
        turn_id=pending.turn_id,
        call_id=pending.tool_call["call_id"],
        tool_name="publish",
        decision=decision,
        approved_by="demo",
    )


def _agent_messages(repository, thread_id):
    return [m for m in repository.list_messages(thread_id) if m.role == "agent"]


def test_pending_call_is_not_executed_and_is_audited_with_its_thread():
    _, repository, request, pending, seen = _setup()

    assert seen["calls"] == []
    assert [c.thread_id for c in seen["pending"]] == [pending.thread.id]
    assert pending.turn_id == uuid5(pending.thread.id, request.request_id)
    assert _agent_messages(repository, pending.thread.id) == []


def test_approved_call_composes_persists_and_returns_the_final_answer():
    service, repository, request, pending, seen = _setup()

    result = service.decide_tool_call(_decision(pending))
    replay = service.decide_tool_call(_decision(pending))

    assert [(c.thread_id, c.approved_by) for c in seen["calls"]] == [(pending.thread.id, "demo")]
    assert result.answer == replay.answer == "Listo, ya quedó."
    [message] = _agent_messages(repository, pending.thread.id)
    assert message.idempotency_key == "agent:req-1"
    again = service.process_user_turn(request)
    assert again.replayed is True and again.message.content == "Listo, ya quedó."


def test_rejected_call_gets_a_clear_persisted_answer_without_executing():
    service, repository, _, pending, seen = _setup()

    result = service.decide_tool_call(_decision(pending, "rejected"))

    assert seen["calls"] == []
    assert [c.approved_by for c in seen["rejected"]] == ["demo"]
    assert "rechazada" in result.answer and "no se ejecutó" in result.answer
    assert _agent_messages(repository, pending.thread.id)[0].content == result.answer


def test_failed_critical_tool_is_recorded_as_failed_and_never_retried():
    service, repository, _, pending, seen = _setup({"tool_error": {"code": "x", "message": "y"}})

    for _ in range(2):
        with pytest.raises(ToolExecutionFailedError) as failure:
            service.decide_tool_call(_decision(pending))
        # The saved explanation travels with the error, also on replay.
        assert failure.value.answer == "Listo, ya quedó."

    execution = repository.get_tool_execution(pending.thread.id, pending.tool_call["call_id"])
    assert execution.status == "failed"
    assert repository.get_thread(pending.thread.id).status == "active"
    assert len(seen["calls"]) == 1
    assert len(_agent_messages(repository, pending.thread.id)) == 1


def test_simulated_result_is_always_announced_by_the_final_answer():
    service, repository, _, pending, _ = _setup({"simulated": True})

    result = service.decide_tool_call(_decision(pending))

    assert "imulaci" in result.answer and "no se envió" in result.answer
    assert "Listo, ya quedó." not in result.answer
    assert _agent_messages(repository, pending.thread.id)[0].content == result.answer
