"""Latency measures: rules router, retriever reuse and the query embedding cache."""

from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app.agent.nodes.router import router_node, rules_route
from app.integrations.settings import IntegrationsSettings, get_integrations_settings
from app.knowledge import retrieval
from app.knowledge.ingestion import GeminiEmbedder
from app.knowledge.settings import KnowledgeSettings


def _state(query: str, *, retrieval_requested: bool = False) -> dict:
    return {"query": query, "retrieval_requested": retrieval_requested, "messages": []}


class ExplodingModel:
    def generate(self, _: str):
        raise AssertionError("the rules router must not call the model")


@pytest.mark.parametrize("query", ["Hola", "¡Gracias!", "ok", "buenos días", "sí claro"])
def test_small_talk_skips_retrieval(query):
    assert rules_route(_state(query)) == "reasoning"


@pytest.mark.parametrize(
    "query",
    [
        "¿Cuál es el horario de atención?",
        "requisitos para inscribirme",
        "pedido?",
        "precios",  # a one-word lookup must still reach the documents
        "horarios de atención",
    ],
)
def test_questions_search_the_documents(query):
    assert rules_route(_state(query)) == "rag"


def test_an_explicit_retrieval_request_always_searches():
    assert rules_route(_state("hola", retrieval_requested=True)) == "rag"


def test_rules_mode_never_calls_the_model_and_keeps_the_fallback_signal():
    state = _state("Compara las alternativas y justifica la decisión paso a paso.")

    update = router_node(state, ExplodingModel(), mode="rules")  # type: ignore[arg-type]

    assert update == {"route": "rag", "fallback_eligible": True}


def test_model_mode_still_asks_the_model():
    class Model:
        def generate(self, _: str):
            return SimpleNamespace(text="reasoning", raw_payload={})

    update = router_node(_state("¿Cuál es el horario?"), Model(), mode="llm")  # type: ignore[arg-type]

    assert update["route"] == "reasoning"


def test_rules_router_is_the_production_default(monkeypatch):
    monkeypatch.delenv("AGENT_ROUTER_MODE", raising=False)
    get_integrations_settings.cache_clear()

    assert IntegrationsSettings(_env_file=None).agent_router_mode == "rules"


def _knowledge_settings() -> KnowledgeSettings:
    return KnowledgeSettings(
        _env_file=None,
        database_url=SecretStr("postgresql://x:y@localhost/db"),
        gemini_api_key=SecretStr("key"),
        retrieval_mode="hybrid",
    )


def test_the_configured_retriever_is_built_once_per_settings(monkeypatch):
    built = []
    monkeypatch.setattr(
        retrieval,
        "PostgresHybridRetriever",
        lambda settings: built.append(settings) or (lambda query: []),
    )
    settings = _knowledge_settings()

    first = retrieval.build_configured_retriever(settings)
    second = retrieval.build_configured_retriever(settings)

    assert first is second and len(built) == 1


def test_repeated_questions_reuse_the_query_embedding(monkeypatch):
    calls = []

    class Models:
        def embed_content(self, **kwargs):
            calls.append(kwargs["contents"])
            values = [1.0] + [0.0] * 767
            return SimpleNamespace(embeddings=[SimpleNamespace(values=values)])

    monkeypatch.setattr(
        "app.knowledge.ingestion.genai.Client", lambda **_: SimpleNamespace(models=Models())
    )
    embedder = GeminiEmbedder(_knowledge_settings())

    first = embedder.embed_query("¿Cuál es el horario?")
    again = embedder.embed_query("  ¿cuál es   el horario?  ")
    other = embedder.embed_query("¿Dónde están?")

    assert first == again and len(first) == 768 and other
    assert len(calls) == 2
    first[0] = 99.0
    assert embedder.embed_query("¿Cuál es el horario?")[0] == 1.0
