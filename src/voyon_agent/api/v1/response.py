"""Unified API response wrapper — every v1 endpoint returns ``ApiResponse[T]``.

Provides consistent structure, traceability (``request_id``), and clear
error signalling across all endpoints.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ApiResponse(BaseModel, Generic[T]):
    """Standard response envelope for all API v1 endpoints.

    All responses — success and failure — are wrapped in this structure
    so clients have a single, predictable shape to parse.
    """

    success: bool
    status_code: int
    message: str
    data: T | None = None
    errors: list[str] | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    request_id: str = ""

    @classmethod
    def ok(
        cls,
        data: T,
        message: str = "Success",
        request_id: str = "",
        status_code: int = 200,
    ) -> ApiResponse[T]:
        """Create a success response."""
        return cls(
            success=True,
            status_code=status_code,
            message=message,
            data=data,
            request_id=request_id,
        )

    @classmethod
    def created(
        cls,
        data: T,
        message: str = "Created",
        request_id: str = "",
    ) -> ApiResponse[T]:
        """Create a 201 response for resource creation."""
        return cls(
            success=True,
            status_code=201,
            message=message,
            data=data,
            request_id=request_id,
        )

    @classmethod
    def error(
        cls,
        status_code: int,
        message: str,
        errors: list[str] | None = None,
        request_id: str = "",
    ) -> ApiResponse[None]:
        """Create an error response."""
        return cls(
            success=False,
            status_code=status_code,
            message=message,
            errors=errors,
            request_id=request_id,
        )


class PaginatedData(BaseModel, Generic[T]):
    """Wrapper for paginated list responses."""

    items: list[T]
    total: int
    page: int
    page_size: int
    has_next: bool
