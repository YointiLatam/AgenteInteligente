"""Lazy construction of the ``ConversationService`` from the existing pieces.

Environment needed (nothing is read or connected at import time):

- ``DATABASE_URL``: conversations repository and LangGraph checkpointer (PostgreSQL).
- ``LLM_PROVIDER`` and that provider's key (``GEMINI_API_KEY`` by default): the model client.
- ``ORDERS_DATABASE_URL``: read-only user for the order status tool.
- Retrieval (RAG) resolves its own configuration lazily when the RAG branch runs.

The ``app.tools`` catalog reaches the graph through ``app.tools.agent_adapter``; every execution
is audited in ``tool_audit_log``.

Usage:
    with open_conversation_service() as service:      # plain code / background tasks
        service.process_user_turn(...)

    service: Annotated[ConversationService, Depends(get_conversation_service)]   # routes

Both paths can be replaced in tests with ``app.dependency_overrides``.
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from uuid import UUID

from fastapi import HTTPException, status

from app.admin.rbac import load_user
from app.admin.repository import get_admin_store_opener
from app.agent.checkpointer import CheckpointerConfigurationError, postgres_checkpointer
from app.agent.tools import ToolRegistry
from app.conversations.repository import (
    ConversationPersistenceError,
    postgres_conversation_repository,
)
from app.conversations.service import ConversationService
from app.integrations.gemini import GeminiNotConfigured
from app.integrations.settings import get_integrations_settings
from app.knowledge.retrieval import configured_retriever
from app.knowledge.settings import get_knowledge_settings
from app.llm.factory import build_llm_client
from app.tools.agent_adapter import build_agent_registry
from app.tools.audit_pg import ConnectingPgAuditSink
from app.tools.orders import OrdersSettings, PgOrderRepository
from app.tools.registry import build_default_registry

logger = logging.getLogger(__name__)

ServiceOpener = Callable[[], AbstractContextManager[ConversationService]]


class ServiceNotConfigured(RuntimeError):
    """A piece of the conversation service cannot be built with the current environment."""


def _database_url() -> str:
    url = get_knowledge_settings().database_url
    if url is None:
        raise ServiceNotConfigured("Falta DATABASE_URL para la auditoría")
    return url.get_secret_value()


def _approver_id(client: str) -> UUID | None:
    """UUID in ``users`` of an already authorized approver; None leaves the audit column empty."""
    try:
        user = load_user(get_admin_store_opener(), client)
        return UUID(user.id) if user else None
    except Exception:
        logger.exception("No se pudo identificar a quien aprobó para la auditoría")
        return None


def build_tool_registry() -> ToolRegistry:
    """The audited tool catalog as the agent graph consumes it. Connects to nothing yet."""
    audit = ConnectingPgAuditSink(_database_url)
    catalog = build_default_registry(
        audit=audit,
        settings=get_integrations_settings(),
        orders_repository=PgOrderRepository(OrdersSettings().orders_database_url),
    )
    return build_agent_registry(catalog, audit=audit, resolve_approver=_approver_id)


@contextmanager
def open_conversation_service() -> Iterator[ConversationService]:
    """Open the DB connections and build a service; they are closed when the block ends.

    Only construction maps to ``ServiceNotConfigured``: errors raised while the service is in
    use reach the caller with their own type.
    """
    with ExitStack() as stack:
        try:
            repository = stack.enter_context(postgres_conversation_repository())
            checkpointer = stack.enter_context(postgres_checkpointer())
            llm = build_llm_client()
        except (
            ConversationPersistenceError,
            CheckpointerConfigurationError,
            GeminiNotConfigured,
        ) as error:
            raise ServiceNotConfigured(str(error)) from error
        yield ConversationService(
            repository,
            checkpointer,
            retriever=configured_retriever,
            gemini_client=llm,
            tool_registry=build_tool_registry(),
        )


def get_conversation_service_opener() -> ServiceOpener:
    """Dependency returning the opener; override it in tests or in other composition roots."""
    return open_conversation_service


def get_conversation_service() -> Iterator[ConversationService]:
    """FastAPI dependency (per request). Maps a missing configuration to HTTP 503."""
    try:
        with open_conversation_service() as service:
            yield service
    except ServiceNotConfigured as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Servicio de conversación no configurado"
        ) from error
