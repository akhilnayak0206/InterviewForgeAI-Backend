"""Gives every request an id, logs the result and records how long it took."""

from __future__ import annotations

import logging
import re
import time
import uuid

from app.observability.logs import request_id
from app.observability.metrics import HTTP_SECONDS

logger = logging.getLogger(__name__)

# An id from outside ends up in the logs, so only harmless characters are accepted.
SAFE_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
QUIET = {"/health", "/ready", "/metrics"}  # asked every few seconds


class RequestLogMiddleware:
    """Plain ASGI middleware: FastAPI's BaseHTTPMiddleware would sit in the way of streams."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        given = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        current = given if SAFE_ID.fullmatch(given) else uuid.uuid4().hex[:12]
        request_id.set(current)
        status = 500
        started = time.perf_counter()

        async def send_with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-request-id", current.encode()),
                ]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            seconds = time.perf_counter() - started
            # "/sessions/{session_id}" instead of the real path: ids would flood the metrics.
            route = getattr(scope.get("route"), "path", "unknown")
            HTTP_SECONDS.labels(scope["method"], route, status).observe(seconds)
            if scope["path"] not in QUIET:
                logger.info(
                    "%s %s | status=%d | ms=%d",
                    scope["method"],
                    scope["path"],
                    status,
                    seconds * 1000,
                )
