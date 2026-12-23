"""One id per HTTP request. It is in every log line and audit row that the request causes, and in the X-Request-Id response header,
so one chat message can be followed through all its tool calls. Nothing here logs tokens, query strings or message text."""
import contextvars
import json
import logging
import secrets
import time

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
log = logging.getLogger("twiggy.http")
_QUIET = ("/health", "/static")


def event(name: str, **fields) -> str:
    """One structured log line."""
    return json.dumps({"event": name, "request": request_id.get(), **fields}, default=str)


class RequestTrace:
    """Pure ASGI, so streamed replies are not buffered."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        rid, status, t0 = secrets.token_hex(6), 0, time.perf_counter()

        async def send_with_id(msg):
            nonlocal status
            if msg["type"] == "http.response.start":
                status = msg["status"]
                msg = {**msg, "headers": [*msg.get("headers", []), (b"x-request-id", rid.encode())]}
            await send(msg)
        reset = request_id.set(rid)
        try:
            await self.app(scope, receive, send_with_id)
        finally:
            if not scope["path"].startswith(_QUIET):
                log.info(event("http", method=scope["method"], path=scope["path"][:100], status=status,
                               ms=int((time.perf_counter() - t0) * 1000)))
            request_id.reset(reset)
