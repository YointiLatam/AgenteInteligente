"""The model may chain read tools within a turn; critical tools still wait for approval."""

from langgraph.checkpoint.memory import InMemorySaver

from app.agent.graph import build_agent_graph, invoke_agent
from app.agent.nodes.reasoning import MAX_TOOL_STEPS
from app.agent.tools import AgentTool, ToolEffect, ToolRegistry
from app.integrations.gemini import GeminiResult, LLMToolResult, ToolCallRequest


class ScriptedModel:
    """Answers each ``generate_with_tools`` with the next scripted decision."""

    def __init__(self, decisions, final="Respuesta final."):
        self.decisions, self.final = list(decisions), final
        self.tool_prompts, self.text_prompts = [], []

    def generate_with_tools(self, prompt, declarations):
        self.tool_prompts.append(prompt)
        decision = self.decisions.pop(0) if self.decisions else None
        if isinstance(decision, str):
            return LLMToolResult(decision, {"input_tokens": 1})
        return LLMToolResult("", {"input_tokens": 1}, decision)

    def generate(self, prompt):
        self.text_prompts.append(prompt)
        return GeminiResult(self.final, {"input_tokens": 1})


def _registry(executed):
    declaration = {"name": "lookup", "description": "d", "parameters": {"type": "object"}}
    publish = {"name": "publish", "description": "d", "parameters": {"type": "object"}}

    def lookup(arguments):
        executed.append(arguments)
        return {"found": arguments.get("id")}

    return ToolRegistry(
        {
            "lookup": AgentTool("lookup", ToolEffect.READ, lookup, declaration),
            "publish": AgentTool(
                "publish", ToolEffect.EXTERNAL_WRITE, lambda a: {"ok": True}, publish
            ),
        }
    )


def _state():
    return {"query": "Compara los pedidos 1 y 2", "retrieval_requested": False, "turn_id": "t1"}


def _run(model, executed, checkpointer=None):
    return invoke_agent(
        _state(),
        gemini_client=model,
        tool_registry=_registry(executed),
        retriever=lambda _: [],
        checkpointer=checkpointer or InMemorySaver(),
        thread_id="loop",
        recursion_limit=4,
    )


def test_the_model_chains_two_tools_and_answers_from_their_results():
    executed = []
    model = ScriptedModel(
        [ToolCallRequest("lookup", {"id": 1}), ToolCallRequest("lookup", {"id": 2}), "Comparados."]
    )

    result = _run(model, executed)

    assert executed == [{"id": 1}, {"id": 2}]
    assert result["answer"] == "Comparados."
    assert result["completed_turn_id"] == "t1" and result["execution_status"] == "completed"
    assert '"found": 1' in model.tool_prompts[1]
    assert '"found": 1' in model.tool_prompts[2] and '"found": 2' in model.tool_prompts[2]
    assert "nunca repitas" in model.tool_prompts[2]
    assert "nunca repitas" not in model.tool_prompts[0]
    assert result["messages"][-1]["raw_payload"]["input_tokens"] == 3  # all three calls


def test_a_repeated_call_is_not_executed_twice():
    executed = []
    model = ScriptedModel([ToolCallRequest("lookup", {"id": 1})] * 3)

    result = _run(model, executed)

    assert executed == [{"id": 1}]
    assert result["answer"] == "Respuesta final."
    assert '"found": 1' in model.text_prompts[-1]


def test_the_number_of_rounds_is_capped():
    executed = []
    model = ScriptedModel([ToolCallRequest("lookup", {"id": n}) for n in range(10)])

    result = _run(model, executed)

    assert len(executed) == MAX_TOOL_STEPS
    assert result["answer"] == "Respuesta final."
    assert len(model.tool_prompts) == MAX_TOOL_STEPS


def test_a_critical_tool_after_a_read_tool_still_waits_for_approval():
    executed = []
    saver = InMemorySaver()
    model = ScriptedModel([ToolCallRequest("lookup", {"id": 1}), ToolCallRequest("publish", {})])

    result = _run(model, executed, saver)
    snapshot = build_agent_graph(
        gemini_client=model, tool_registry=_registry([]), checkpointer=saver
    ).get_state({"configurable": {"thread_id": "loop"}})

    assert executed == [{"id": 1}]
    assert result["execution_status"] == "pending_approval"
    assert snapshot.next == ("critical_tools",)
    assert snapshot.values["pending_tool_call"]["tool_name"] == "publish"


def test_a_new_turn_starts_without_the_previous_tool_history():
    executed = []
    saver = InMemorySaver()
    _run(ScriptedModel([ToolCallRequest("lookup", {"id": 1}), "Hecho."]), executed, saver)

    second = ScriptedModel(["Hola de nuevo."])
    result = _run(second, executed, saver)

    assert result["tool_history"] == [] and result["answer"] == "Hola de nuevo."
    assert "RESULTADO_HERRAMIENTA_NO_CONFIABLE" not in second.tool_prompts[0]
