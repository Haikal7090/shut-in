"""Request-id middleware and the last-resort 500 handler.

:class:`RequestContextMiddleware` is a pure ASGI middleware that:

* takes the request id from the ``X-Request-ID`` request header when it is a short, safe token
  (``[A-Za-z0-9._:-]``, at most 64 characters), and otherwise generates one (``uuid4().hex``);
* stores it in the request state (``request.state.request_id``, read with :func:`request_id_of`)
  and returns it in the ``X-Request-ID`` response header of every response;
* catches any exception that no registered handler converted (see ``shutin_api.errors``), logs
  the traceback server-side with the request id, and returns a generic 500
  ``{"error": "internal_error", "message": "internal server error", "request_id": ...}``.
  The body never contains the exception text.

Why the 500 is produced here and not by an ``Exception`` handler: Starlette runs ``Exception``
handlers in its outermost ``ServerErrorMiddleware``, outside the CORS middleware, so the browser
would see a CORS failure instead of the error body. ``create_app`` adds this middleware inside
the CORS middleware, so the 500 response still carries the CORS headers.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Final

from starlette.datastructures import MutableHeaders
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from shutin_api.models import ErrorBody

__all__ = ["REQUEST_ID_HEADER", "RequestContextMiddleware", "request_id_of"]

logger = logging.getLogger("shutin_api.requests")

REQUEST_ID_HEADER: Final = "X-Request-ID"
_REQUEST_ID_HEADER_RAW: Final = REQUEST_ID_HEADER.lower().encode("latin-1")
_STATE_KEY: Final = "request_id"
_SAFE_REQUEST_ID: Final = re.compile(r"[A-Za-z0-9._:-]{1,64}")


def request_id_of(conn: HTTPConnection) -> str:
    """Request id of the current request (set by :class:`RequestContextMiddleware`)."""
    return str(conn.scope.get("state", {}).get(_STATE_KEY) or "unknown")


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope.get("headers", ()):
        if name == _REQUEST_ID_HEADER_RAW:
            text = value.decode("latin-1").strip()
            return text if _SAFE_REQUEST_ID.fullmatch(text) else None
    return None


class RequestContextMiddleware:
    """Assigns a request id to every HTTP request and converts unhandled errors to a generic 500."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        scope.setdefault("state", {})[_STATE_KEY] = request_id
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            logger.exception(
                "unhandled error request_id=%s %s %s",
                request_id,
                scope.get("method"),
                scope.get("path"),
            )
            if response_started:  # the status line is already sent; nothing safe left to do
                raise
            body = ErrorBody(
                error="internal_error", message="internal server error", request_id=request_id
            )
            response = JSONResponse(
                body.model_dump(exclude_none=True),
                status_code=500,
                headers={REQUEST_ID_HEADER: request_id},
            )
            await response(scope, receive, send)
