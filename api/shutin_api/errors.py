"""Translate core errors into safe HTTP error bodies (:class:`~shutin_api.models.ErrorBody`).

Mapping (the handler for the most specific class in the exception's MRO wins):

=====================================================  ======  =========================
Exception                                              Status  ``error``
=====================================================  ======  =========================
``RequestValidationError`` (bad query/path/body)       422     ``validation_error``
``pydantic.ValidationError`` raised inside a route     422     ``validation_error``
``UnknownStageError`` / ``UnknownPlaneError``          404     ``not_found``
``StressConfigError``                                  400     ``stress_config_error``
``FpaParseError`` / ``CatalogueParseError`` /          500     ``data_error``
``SurveyParseError`` / ``SliceFormatError``
other ``ShutinError`` / ``ValueError``                 400     ``invalid_request``
``HTTPException`` (unknown route, 405, 503, ...)       status  by status
anything else                                          500     ``internal_error``
=====================================================  ======  =========================

The last row is produced by :class:`~shutin_api.middleware.RequestContextMiddleware`.

Rules for every body:

* **No file-system paths.** Messages pass through :func:`safe_message`, which replaces anything
  that looks like a Windows or POSIX path with ``<path>`` and truncates long text.
* **No raw data.** Validation errors list the field location and the validator message, never the
  submitted value. Parse errors of server-side data (whose core messages quote the offending
  ``.FPA`` line or catalogue cell) get a fixed message; the details go to the server log.
* Every body carries the ``request_id`` that is also in the ``X-Request-ID`` response header.

Why ``StressConfigError`` is a 400: Requirement 8.1 says a missing or ``TODO`` stress value must
block the computation "with a clear message". The message names the config key (``key``), which
is safe to show. When the committed stress config is broken at startup the app starts in a
degraded mode (see ``shutin_api.main``), and every route that needs stage data answers with this
400 instead of the server refusing to start.

Why server-side parse errors are a 500: the API does not accept uploaded files, so a parse error
during a request means the server's own processed data is bad, not the request.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from http import HTTPStatus
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from shutin_core.errors import (
    CatalogueParseError,
    FpaParseError,
    ShutinError,
    StressConfigError,
    SurveyParseError,
    UnknownPlaneError,
    UnknownStageError,
)
from shutin_core.ingest.slices import SliceFormatError

from shutin_api.middleware import request_id_of
from shutin_api.models import ErrorBody, ErrorCode, FieldError

__all__ = ["ERROR_RESPONSES", "error_response", "install_error_handlers", "safe_message"]

logger = logging.getLogger("shutin_api.errors")

MAX_MESSAGE_CHARS: Final = 300
MAX_FIELD_MESSAGE_CHARS: Final = 200
MAX_FIELD_ERRORS: Final = 20

# A drive-letter or UNC path (C:\data\x, D:/x, \\server\share\x); the drive letter must not
# follow a letter or digit, so URLs such as http://host are left alone.
_WINDOWS_PATH: Final = re.compile(
    r"(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\[^\\\s'\"]+\\)[^\s'\"<>|]*"
)
# An absolute POSIX path with at least two segments (/home/user/x). Unit ratios such as psi/ft
# or bbl/min are not matched because the slash follows a word character.
_POSIX_PATH: Final = re.compile(r"(?<![\w.~:/])/(?:[^\s/'\"]+/)+[^\s/'\"]*")

_DATA_ERROR_MESSAGES: Final[Mapping[type[Exception], str]] = {
    FpaParseError: "pumping telemetry data could not be parsed",
    CatalogueParseError: "microseismic catalogue data could not be parsed",
    SurveyParseError: "well survey data could not be parsed",
}

ERROR_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    400: {"model": ErrorBody, "description": "Rejected argument, or the stress config blocks it"},
    404: {"model": ErrorBody, "description": "Unknown stage or fault plane"},
    422: {"model": ErrorBody, "description": "A request field is missing or invalid"},
    500: {"model": ErrorBody, "description": "Server data unreadable, or unexpected error"},
    503: {"model": ErrorBody, "description": "Stage data is still loading"},
}
"""OpenAPI ``responses`` for routers that use stage data: ``APIRouter(responses=ERROR_RESPONSES)``.
Declaring 422 here also replaces FastAPI's default validation-error schema with :class:`ErrorBody`,
so the generated TypeScript types match the bodies actually sent."""

_STATUS_CODES: Final[Mapping[int, ErrorCode]] = {
    404: "not_found",
    405: "method_not_allowed",
    422: "validation_error",
    503: "service_unavailable",
}


def safe_message(text: object, *, limit: int = MAX_MESSAGE_CHARS) -> str:
    """Return ``text`` with file-system paths replaced by ``<path>``, on one line, truncated."""
    message = _WINDOWS_PATH.sub("<path>", str(text))
    message = _POSIX_PATH.sub("<path>", message)
    message = " ".join(message.split())
    if len(message) > limit:
        message = message[: limit - 1].rstrip() + "…"
    return message


def error_response(
    request: Request,
    status_code: int,
    error: ErrorCode,
    message: str,
    *,
    key: str | None = None,
    fields: list[FieldError] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build an :class:`ErrorBody` JSON response carrying the request id."""
    body = ErrorBody(
        error=error,
        message=message,
        request_id=request_id_of(request),
        key=key,
        fields=fields,
    )
    return JSONResponse(
        body.model_dump(exclude_none=True), status_code=status_code, headers=dict(headers or {})
    )


def _field_errors(errors: Iterable[Mapping[str, Any]]) -> list[FieldError]:
    fields: list[FieldError] = []
    for err in errors:
        if len(fields) == MAX_FIELD_ERRORS:
            break
        loc = ".".join(str(part) for part in err.get("loc", ())) or "<request>"
        fields.append(
            FieldError(
                field=safe_message(loc, limit=MAX_FIELD_MESSAGE_CHARS),
                message=safe_message(err.get("msg", "invalid value"), limit=MAX_FIELD_MESSAGE_CHARS),
            )
        )
    return fields


def _log_client_error(request: Request, status_code: int, exc: Exception) -> None:
    logger.info(
        "%d %s request_id=%s %s %s: %s",
        status_code,
        type(exc).__name__,
        request_id_of(request),
        request.method,
        request.url.path,
        exc,
    )


# ---- Handlers -----------------------------------------------------------------------------------


async def _request_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    fields = _field_errors(exc.errors())
    _log_client_error(request, 422, exc)
    return error_response(request, 422, "validation_error", "request validation failed", fields=fields)


async def _model_validation_error(request: Request, exc: ValidationError) -> JSONResponse:
    # A model built from request data inside a route rejected it. Logged with the traceback in
    # case it is a server-side bug; the body lists only locations and validator messages.
    fields = _field_errors(exc.errors(include_url=False, include_context=False, include_input=False))
    logger.warning(
        "422 model ValidationError request_id=%s %s %s",
        request_id_of(request),
        request.method,
        request.url.path,
        exc_info=exc,
    )
    return error_response(request, 422, "validation_error", "invalid input", fields=fields)


async def _not_found(request: Request, exc: Exception) -> JSONResponse:
    _log_client_error(request, 404, exc)
    return error_response(request, 404, "not_found", safe_message(exc))


async def _stress_config_error(request: Request, exc: StressConfigError) -> JSONResponse:
    logger.error(
        "400 StressConfigError request_id=%s %s %s: %s",
        request_id_of(request),
        request.method,
        request.url.path,
        exc,
    )
    return error_response(
        request,
        400,
        "stress_config_error",
        safe_message(f"stress configuration blocks this computation: {exc}"),
        key=safe_message(exc.key, limit=MAX_FIELD_MESSAGE_CHARS),
    )


async def _data_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        "500 %s request_id=%s %s %s: %s",
        type(exc).__name__,
        request_id_of(request),
        request.method,
        request.url.path,
        exc,
        exc_info=exc,
    )
    if isinstance(exc, SliceFormatError):
        message = f"processed data for stage {exc.stage} is unreadable"
    else:
        message = next(
            (text for cls, text in _DATA_ERROR_MESSAGES.items() if isinstance(exc, cls)),
            "server data could not be read",
        )
    return error_response(request, 500, "data_error", message)


async def _invalid_request(request: Request, exc: Exception) -> JSONResponse:
    _log_client_error(request, 400, exc)
    return error_response(request, 400, "invalid_request", safe_message(exc) or "invalid request")


async def _http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    status_code = exc.status_code
    try:
        phrase = HTTPStatus(status_code).phrase
    except ValueError:
        phrase = "HTTP error"
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail else phrase
    return error_response(
        request,
        status_code,
        _STATUS_CODES.get(status_code, "http_error"),
        safe_message(detail),
        headers=exc.headers,
    )


def install_error_handlers(app: FastAPI) -> None:
    """Register every handler in the module docstring's table on ``app``."""
    app.add_exception_handler(RequestValidationError, _request_validation_error)
    app.add_exception_handler(ValidationError, _model_validation_error)
    app.add_exception_handler(UnknownStageError, _not_found)
    app.add_exception_handler(UnknownPlaneError, _not_found)
    app.add_exception_handler(StressConfigError, _stress_config_error)
    for data_error in (FpaParseError, CatalogueParseError, SurveyParseError, SliceFormatError):
        app.add_exception_handler(data_error, _data_error)
    app.add_exception_handler(ShutinError, _invalid_request)
    app.add_exception_handler(ValueError, _invalid_request)
    app.add_exception_handler(StarletteHTTPException, _http_exception)
