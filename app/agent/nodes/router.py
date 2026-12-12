"""Clasificación de la ruta mediante el generador textual configurado."""

import re
from typing import Literal

from app.agent.nodes.memory import conversation_context
from app.agent.nodes.telemetry import traced_generate, usage_update
from app.agent.state import AgentState
from app.integrations.gemini import TextGenerator

Route = Literal["rag", "reasoning"]

_COMPLEXITY_TERMS = (
    "analiza",
    "compar",
    "evalúa",
    "evalua",
    "ventaja",
    "desventaja",
    "alternativa",
    "trade-off",
    "tradeoff",
    "justifica",
    "paso a paso",
)
_MULTI_SOURCE_TERMS = ("relaciona", "contrasta", "sintetiza", "varias fuentes")


def _fallback_route(state: AgentState) -> Route:
    return "rag" if state["retrieval_requested"] else "reasoning"


def _router_prompt(state: AgentState) -> str:
    return (
        "Clasifica la consulta para un asistente. Responde solo una palabra: 'rag' si "
        "requiere recuperar contexto documental, o 'reasoning' si puede responderse sin "
        "recuperación. La señal retrieval_requested es "
        f"{state['retrieval_requested']}.\n"
        f"Memoria conversacional:\n{conversation_context(state)}\n"
        f"Consulta actual: {state['query']}"
    )


def _fallback_eligible(state: AgentState) -> bool:
    """Marca señales explícitas de razonamiento complejo sin otra llamada al modelo."""
    query = state["query"].lower()
    multiple_subtasks = len(re.findall(r"(?:^|[\n;])\s*(?:\d+[.)-]|[-*])", query)) >= 2
    multiple_questions = query.count("?") >= 2
    complex_request = any(term in query for term in _COMPLEXITY_TERMS)
    multiple_sources = state["retrieval_requested"] and any(
        term in query for term in _MULTI_SOURCE_TERMS
    )
    return multiple_subtasks or multiple_questions or complex_request or multiple_sources


_SMALL_TALK = frozenset(
    {
        "hola",
        "buenas",
        "buenos días",
        "buenas tardes",
        "buenas noches",
        "gracias",
        "muchas gracias",
        "ok",
        "vale",
        "perfecto",
        "listo",
        "adiós",
        "chao",
        "hasta luego",
    }
)


def rules_route(state: AgentState) -> Route:
    """Ruta sin llamar al modelo: se busca en los documentos salvo en charla trivial."""
    if state["retrieval_requested"]:
        return "rag"
    query = re.sub(r"[¡!¿?.,;:]", " ", state["query"].lower())
    words = query.split()
    if " ".join(words) in _SMALL_TALK or (len(words) < 3 and "?" not in state["query"]):
        return "reasoning"
    return "rag"


def router_node(
    state: AgentState,
    gemini_client: TextGenerator | None = None,
    mode: Literal["rules", "llm"] = "llm",
) -> dict[str, Route | bool | list]:
    """Clasifica entre RAG y razonamiento; degrada a la regla previa ante fallos."""
    fallback = _fallback_route(state)
    fallback_eligible = _fallback_eligible(state)
    if mode == "rules":
        return {"route": rules_route(state), "fallback_eligible": fallback_eligible}
    if gemini_client is None:
        return {"route": fallback, "fallback_eligible": fallback_eligible}
    calls: list = []
    try:
        prompt = _router_prompt(state)
        generate_for_task = getattr(gemini_client, "generate_for_task", None)
        result = traced_generate(
            "router",
            lambda: generate_for_task(prompt, task="router")
            if generate_for_task is not None
            else gemini_client.generate(prompt),
            calls,
        )
        candidate = result.text.strip().lower()
        route: Route = candidate if candidate in {"rag", "reasoning"} else fallback
        raw_payload = result.raw_payload
    except Exception:
        route = fallback
        raw_payload = {"error": "classification_unavailable"}
    messages = [
        *state.get("messages", []),
        {"role": "router", "content": route, "raw_payload": raw_payload},
    ]
    return {
        "route": route,
        "fallback_eligible": fallback_eligible,
        "messages": messages,
        **usage_update(state, calls),
    }


def route_after_router(state: AgentState) -> Route:
    """Devuelve el siguiente nodo después de que Router actualiza el estado."""
    return state["route"] or "reasoning"
