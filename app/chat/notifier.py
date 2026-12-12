"""Instant notices from the server to the open chats of a conversation.

When someone approves or rejects a pending action (from the admin panel or from another chat),
every widget subscribed to that conversation receives the ``approval_result`` frame at once,
without waiting for its next message.

The hub lives in memory, which is enough while the API runs as a single process (the current
``uvicorn`` command has no ``--workers``). With several processes or instances, a decision taken
in one process would not reach sockets held by another: the same interface would then publish
through Redis pub/sub (already deployed in ``deploy/docker-compose.prod.yml``).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any, Literal
from uuid import UUID

logger = logging.getLogger(__name__)

Send = Callable[[dict[str, Any]], Awaitable[None]]
DecisionSource = Literal["chat", "panel"]


class ApprovalNotifier:
    """Subscriptions by conversation (``thread_id``); one callback per open socket."""

    def __init__(self) -> None:
        self._subscribers: dict[UUID, list[Send]] = {}

    def subscribe(self, thread_id: UUID, send: Send) -> Callable[[], None]:
        """Register ``send`` for the thread; returns the function that unsubscribes it."""
        callbacks = self._subscribers.setdefault(thread_id, [])
        if send not in callbacks:
            callbacks.append(send)

        def unsubscribe() -> None:
            current = self._subscribers.get(thread_id)
            if current is None:
                return
            if send in current:
                current.remove(send)
            if not current:
                del self._subscribers[thread_id]

        return unsubscribe

    def subscribers(self, thread_id: UUID) -> int:
        return len(self._subscribers.get(thread_id, []))

    async def publish(
        self, thread_id: UUID, frame: dict[str, Any], *, exclude: Send | None = None
    ) -> int:
        """Send ``frame`` to every socket of the thread; returns how many received it.

        A socket that fails (closed in the meantime) is dropped and never stops the others.
        """
        delivered = 0
        for send in list(self._subscribers.get(thread_id, [])):
            if send is exclude:
                continue
            try:
                await send(frame)
                delivered += 1
            except Exception:
                logger.info("Se descartó un socket cerrado de la conversación %s", thread_id)
                callbacks = self._subscribers.get(thread_id, [])
                if send in callbacks:
                    callbacks.remove(send)
        if not self._subscribers.get(thread_id):
            self._subscribers.pop(thread_id, None)
        return delivered


def decision_frame(
    thread_id: UUID, result: dict[str, Any], source: DecisionSource
) -> dict[str, Any]:
    """The broadcast form of an ``approval_result``: who decided and for which conversation."""
    return {
        "type": "approval_result",
        "call_id": result["call_id"],
        "status": result["status"],
        "thread_id": str(thread_id),
        "decided_by": source,
    }


@lru_cache
def get_approval_notifier() -> ApprovalNotifier:
    """Process-wide hub (FastAPI dependency; tests override it)."""
    return ApprovalNotifier()
