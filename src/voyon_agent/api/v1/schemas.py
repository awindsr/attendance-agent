"""API v1 request/response DTOs — distinct from domain models.

These are the shapes clients see; they decouple the API contract from
the internal domain models.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    """Login credentials from the frontend."""

    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=200)


class LoginResponse(BaseModel):
    """Returned after successful login."""

    token: str
    user_id: int
    employee_id: int | None = None
    company_id: int
    short_name: str
    username: str
    employee_photo: str | None = None


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    """Start a new conversation turn or send a message."""

    query: str = Field(..., min_length=1, max_length=1000)
    thread_id: str | None = None  # None = new conversation


class ChatResponse(BaseModel):
    """Response from the agent."""

    thread_id: str
    response: str
    interrupted: bool = False
    interrupt_payload: dict | None = None  # clarification or confirmation


class ResumeRequest(BaseModel):
    """Resume an interrupted conversation (answer clarification or confirm write)."""

    value: str | dict  # text answer or {"approved": true/false}
