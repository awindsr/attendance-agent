"""API middleware — request ID injection and global exception handling.

Every request gets a unique ``request_id`` for tracing.  Unhandled exceptions
are caught and returned as ``ApiResponse.error(500, ...)`` instead of raw
stack traces.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from voyon_agent.api.v1.response import ApiResponse

logger = logging.getLogger(__name__)


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Inject a unique ``request_id`` into every request and response."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint,
    ) -> Response:
        request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
        request.state.request_id = request_id

        start = time.perf_counter()
        response = await call_next(request)
        elapsed = time.perf_counter() - start

        response.headers["X-Request-ID"] = request_id
        response.headers["X-Response-Time-Ms"] = f"{elapsed * 1000:.1f}"

        logger.info(
            "%s %s → %d (%.1fms) [%s]",
            request.method,
            request.url.path,
            response.status_code,
            elapsed * 1000,
            request_id,
            extra={"request_id": request_id},
        )
        return response


class ExceptionHandlerMiddleware(BaseHTTPMiddleware):
    """Catch unhandled exceptions and return a structured error response."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint,
    ) -> Response:
        try:
            return await call_next(request)
        except Exception as exc:
            request_id = getattr(request.state, "request_id", "unknown")
            logger.exception(
                "Unhandled exception on %s %s",
                request.method,
                request.url.path,
                extra={"request_id": request_id},
            )
            from fastapi.responses import JSONResponse

            error_response = ApiResponse.error(
                status_code=500,
                message="An unexpected error occurred.",
                errors=[str(exc)] if logger.isEnabledFor(logging.DEBUG) else None,
                request_id=request_id,
            )
            return JSONResponse(
                status_code=500,
                content=error_response.model_dump(mode="json"),
            )
