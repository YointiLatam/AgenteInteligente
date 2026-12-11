"""Every model call of a turn is counted once; blocked output never re-enters a prompt."""

from langgraph.checkpoint.memory import InMemorySaver

from app.admin.repository import _USAGE_SQL
from app.conversations.service import ConversationService, UserTurnRequest
from app.integrations.gemini import GeminiResult
from tests.test_conversation_service import MemoryRepository
from tests.test_conversation_tools import _decision, _setup


def _usage(model, tokens):
    return {"provider": "fake", "model": model, "total_tokens": tokens}


class UsageClient:
    def __init__(self, answers=("Respuesta",)):
        self.answers = list(answers)
        self.prompts = []

    def generate(self, prompt):
        self.prompts.append(prompt)
        if prompt.startswith("Clasifica"):
            return GeminiResult("reasoning", _usage("router-model", 3))
        return GeminiResult(self.answers.pop(0), _usage("answer-model", 7))


def _calls(repository, thread_id):
    """The rows the metrics query expands from the stored agent messages."""
    return [
        call
        for message in repository.list_messages(thread_id)
        if message.role == "agent"
        for call in message.raw_payload.get("model_calls") or [message.raw_payload]
    ]


def _request(request_id="req-1", content="Hola"):
    return UserTurnRequest("web_widget", "demo:c1", request_id, content)


def test_plain_turn_counts_both_model_calls_once_even_when_replayed():
    repository = MemoryRepository()
    service = ConversationService(repository, InMemorySaver(), gemini_client=UsageClient())

    result = service.process_user_turn(_request())
    service.process_user_turn(_request())

    calls = _calls(repository, result.thread.id)
    assert [c["model"] for c in calls] == ["router-model", "answer-model"]
    assert sum(c["total_tokens"] for c in calls) == 10
    assert "raw_payload->'model_calls'" in _USAGE_SQL


def test_the_next_turn_counts_only_its_own_calls():
    repository = MemoryRepository()
    client = UsageClient(("Uno", "Dos"))
    service = ConversationService(repository, InMemorySaver(), gemini_client=client)

    service.process_user_turn(_request())
    result = service.process_user_turn(_request("req-2"))

    assert len(_calls(repository, result.thread.id)) == 4


def test_memory_summary_call_is_counted():
    repository = MemoryRepository()
    client = UsageClient(["x " * 3000, "x " * 3000, "resumen", "Tres"])
    service = ConversationService(repository, InMemorySaver(), gemini_client=client)

    for number in range(1, 4):
        result = service.process_user_turn(_request(f"req-{number}", "y " * 1500))

    assert any(p.startswith("Resume la conversación") for p in client.prompts)
    assert len(_calls(repository, result.thread.id)) == len(client.prompts)


def test_tool_turn_counts_router_decision_and_answer_per_model():
    service, repository, _, pending, _ = _setup(client=ToolUsageClient())

    service.decide_tool_call(_decision(pending))
    service.decide_tool_call(_decision(pending))

    calls = _calls(repository, pending.thread.id)
    assert [c["model"] for c in calls] == ["router-model", "decision-model", "answer-model"]
    assert sum(c["total_tokens"] for c in calls) == 21


class ToolUsageClient(UsageClient):
    def generate_with_tools(self, prompt, declarations):
        from app.integrations.gemini import LLMToolResult, ToolCallRequest

        call = ToolCallRequest("publish", {"text": "hola"})
        return LLMToolResult("", _usage("decision-model", 11), call)


def test_blocked_output_does_not_reenter_later_prompts():
    secret = "AIza" + "a" * 24
    client = UsageClient([f"GEMINI_API_KEY={secret}", "Claro"])
    service = ConversationService(MemoryRepository(), InMemorySaver(), gemini_client=client)

    first = service.process_user_turn(_request())
    client.prompts.clear()
    service.process_user_turn(_request("req-2", "¿Qué dijiste?"))

    assert [c["model"] for c in first.message.raw_payload["model_calls"]] == [
        "router-model",
        "answer-model",
    ]
    assert secret not in str(first.message.raw_payload)
    assert client.prompts and all(secret not in prompt for prompt in client.prompts)
