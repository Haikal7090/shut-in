"""HTTP transport envelopes of the API: error bodies and the health check.

These models carry no physics or replay data; the data contracts stay in
``shutin_core/schemas.py``. They live here because they describe HTTP behaviour only (status
codes, request ids). They are still part of the OpenAPI schema, so the frontend's TypeScript
types for them are generated like every other type, never hand-written.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

__all__ = ["ErrorBody", "FieldError", "HealthResponse"]

ErrorCode = Literal[
    "validation_error",  # 422: a request field is missing or invalid
    "not_found",  # 404: unknown stage, plane or route
    "method_not_allowed",  # 405
    "invalid_request",  # 400: a core function rejected an argument (e.g. mu out of range)
    "stress_config_error",  # 400: config/stress_state.yaml blocks the computation (Req 8.1)
    "data_error",  # 500: server-side processed data is unreadable
    "service_unavailable",  # 503: stage data is still loading
    "http_error",  # any other HTTP error status
    "internal_error",  # 500: unexpected error; details are in the server log under request_id
]


class FieldError(BaseModel):
    """One invalid request field."""

    field: str  # dotted location, e.g. "query.t_utc" or "body.plane_id"
    message: str  # validator message; never echoes the submitted value


class ErrorBody(BaseModel):
    """Body of every error response. Never contains file-system paths or raw source data."""

    error: ErrorCode
    message: str
    request_id: str  # same value as the X-Request-ID response header
    key: str | None = None  # dotted stress-config key, for stress_config_error
    fields: list[FieldError] | None = None  # for validation_error


class HealthResponse(BaseModel):
    """``GET /health``: whether stage data is loaded. Carries no physics values."""

    status: Literal["ok", "starting", "degraded"]
    stages: list[int]  # loaded stage numbers, ascending; empty unless status == "ok"
    error: ErrorCode | None = None  # why the app is degraded (e.g. "stress_config_error")
    key: str | None = None  # offending stress-config key when degraded
    message: str | None = None  # safe description of the problem when degraded
