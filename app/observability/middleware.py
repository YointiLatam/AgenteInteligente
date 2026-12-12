"""One span per HTTP request.

Only the method, the route template and the status code are recorded: never the raw path, the
query string, headers or bodies, which may carry tokens or personal data. WebSocket connections
(``/chat/ws`` receives its token in the query string) are passed through untraced.
"""

from __future__ import annotations

from opentelemetry.trace import StatusCode
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.observability.tracing import span

_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


class RequestSpanMiddleware:
    """Plain ASGI middleware, so streaming responses are not buffered."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope["method"] if scope["method"] in _METHODS else "_OTHER"
        name = method if method != "_OTHER" else "HTTP"
        status_code: int | None = None

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        with span(name, **{"http.request.method": method}) as current:
            failed = True
            try:
                await self.app(scope, receive, send_wrapper)
                failed = False
            finally:
                # The router stores the matched route in the scope; unmatched paths stay unnamed.
                template = getattr(scope.get("route"), "path", None)
                if template:
                    current.update_name(f"{name} {template}")
                    current.set_attribute("http.route", template)
                code = status_code or (500 if failed else None)
                if code is not None:
                    current.set_attribute("http.response.status_code", code)
                    if code >= 500:
                        current.set_status(StatusCode.ERROR)
