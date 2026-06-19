"""API v1 router — versioned endpoints under ``/api/v1/``.

Endpoints:
  POST /api/v1/auth/login      — Authenticate via Voyon login, get session token
  POST /api/v1/chat            — Start a new agent conversation turn
  POST /api/v1/chat/{id}/resume — Resume an interrupted conversation
  GET  /api/v1/health          — Health check
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from voyon_agent.api.v1.response import ApiResponse
from voyon_agent.api.v1.schemas import (
    ChatRequest,
    ChatResponse,
    LoginRequest,
    LoginResponse,
    ResumeRequest,
)
from voyon_agent.domain.errors import AttendanceError, InvalidCredentials
from voyon_agent.security.jwt_claims import InvalidSessionToken, extract_identity

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["v1"])


# ---------------------------------------------------------------------------
# Dependency helpers
# ---------------------------------------------------------------------------

def _get_request_id(request: Request) -> str:
    """Extract or generate a request ID for tracing."""
    return getattr(request.state, "request_id", str(uuid.uuid4()))


def _get_provider(request: Request):  # type: ignore[no-untyped-def]
    """Get the AttendanceProvider from app state."""
    return request.app.state.provider


def _get_graph(request: Request):  # type: ignore[no-untyped-def]
    """Get the compiled LangGraph from app state."""
    return request.app.state.graph


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

@router.post(
    "/auth/login",
    response_model=ApiResponse[LoginResponse],
    summary="Authenticate via Voyon HRMS",
    description="Proxies to Voyon's mobile login API and returns a session JWT.",
)
async def login(
    body: LoginRequest,
    request: Request,
    request_id: str = Depends(_get_request_id),
) -> ApiResponse[LoginResponse]:
    """POST /api/v1/auth/login — proxy to Voyon login."""
    provider = _get_provider(request)
    try:
        result = await provider.login(body.username, body.password)
    except InvalidCredentials as exc:
        return ApiResponse.error(
            status_code=401,
            message=exc.message or "Invalid credentials.",
            request_id=request_id,
        )
    except AttendanceError as exc:
        return ApiResponse.error(
            status_code=502,
            message=f"Voyon API error: {exc.message}",
            request_id=request_id,
        )

    return ApiResponse.ok(
        data=LoginResponse(
            token=result.token,
            user_id=result.user_id,
            employee_id=result.employee_id,
            company_id=result.company_id,
            short_name=result.short_name,
            username=result.username,
            employee_photo=result.employee_photo,
        ),
        message="Login successful.",
        request_id=request_id,
    )


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------

@router.post(
    "/chat",
    response_model=ApiResponse[ChatResponse],
    summary="Send a query to the attendance agent",
    description="Start a new conversation or continue an existing one.",
)
async def chat(
    body: ChatRequest,
    request: Request,
    authorization: str = Header(..., description="Bearer token from login"),
    request_id: str = Depends(_get_request_id),
) -> ApiResponse[ChatResponse]:
    """POST /api/v1/chat — start a new agent turn."""
    token = _extract_bearer(authorization)

    # SECURITY: identity is derived from the signed token, never from the client.
    # This binds every "my attendance" / team query to the caller's own employee.
    try:
        identity = extract_identity(token)
    except InvalidSessionToken as exc:
        return ApiResponse.error(
            status_code=401,
            message="Your session is invalid or expired. Please sign in again.",
            errors=[str(exc)],
            request_id=request_id,
        )

    graph = _get_graph(request)
    thread_id = body.thread_id or str(uuid.uuid4())

    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    initial_state = {
        "user_query": body.query,
        # Record this turn so later turns have conversational context. The
        # add_messages reducer appends it to any history already on the thread.
        "messages": [HumanMessage(content=body.query)],
        "voyon_token": token,
        # Identity from the JWT — the logged-in user is both the "self" subject
        # and the manager whose team the team-attendance endpoint reports on.
        "employee_id": identity.employee_id,
        "company_id": identity.company_id,
        "manager_employee_id": identity.employee_id,
        "timezone_offset": identity.timezone_offset,
    }

    try:
        result = await graph.ainvoke(initial_state, config)
    except Exception as exc:
        logger.exception("Graph execution failed for thread %s", thread_id)
        return ApiResponse.error(
            status_code=500,
            message="Agent processing failed. Please try again.",
            errors=[str(exc)],
            request_id=request_id,
        )

    return _build_chat_response(result, thread_id, request_id)


@router.post(
    "/chat/{thread_id}/resume",
    response_model=ApiResponse[ChatResponse],
    summary="Resume an interrupted conversation",
    description="Provide an answer to a clarification question or confirm/reject a write.",
)
async def resume_chat(
    thread_id: str,
    body: ResumeRequest,
    request: Request,
    authorization: str = Header(..., description="Bearer token from login"),
    request_id: str = Depends(_get_request_id),
) -> ApiResponse[ChatResponse]:
    """POST /api/v1/chat/{thread_id}/resume — answer an interrupt."""
    token = _extract_bearer(authorization)

    # SECURITY: re-validate the session on resume so an expired/invalid token
    # cannot drive a pending interrupt (e.g. confirm a write).
    try:
        extract_identity(token)
    except InvalidSessionToken as exc:
        return ApiResponse.error(
            status_code=401,
            message="Your session is invalid or expired. Please sign in again.",
            errors=[str(exc)],
            request_id=request_id,
        )

    graph = _get_graph(request)
    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}

    try:
        result = await graph.ainvoke(Command(resume=body.value), config)
    except Exception as exc:
        logger.exception("Resume failed for thread %s", thread_id)
        return ApiResponse.error(
            status_code=500,
            message="Failed to resume conversation.",
            errors=[str(exc)],
            request_id=request_id,
        )

    return _build_chat_response(result, thread_id, request_id)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@router.get(
    "/health",
    response_model=ApiResponse[dict],
    summary="Health check",
)
async def health_check(
    request: Request,
    request_id: str = Depends(_get_request_id),
) -> ApiResponse[dict]:
    """GET /api/v1/health."""
    return ApiResponse.ok(
        data={"status": "healthy", "version": "1.0.0"},
        request_id=request_id,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_bearer(authorization: str) -> str:
    """Extract the token from an ``Authorization: Bearer <token>`` header."""
    if not authorization:
        raise HTTPException(status_code=401, detail="Authorization header required.")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=401, detail="Invalid Authorization header format. Use: Bearer <token>")
    return parts[1]


def _build_chat_response(
    result: dict[str, Any],
    thread_id: str,
    request_id: str,
) -> ApiResponse[ChatResponse]:
    """Convert graph result to API response, handling interrupts."""
    # Check for interrupts (graph paused for HITL)
    interrupt_data = None
    interrupted = False

    if "__interrupt__" in result:
        interrupted = True
        interrupts = result["__interrupt__"]
        if interrupts:
            interrupt_data = interrupts[0].value if hasattr(interrupts[0], "value") else interrupts[0]

    response_text = result.get("final_response", "")
    if interrupted and not response_text:
        # When interrupted, the response is the interrupt question/confirmation
        response_text = (
            interrupt_data.get("question", "")
            or interrupt_data.get("message", "")
            if isinstance(interrupt_data, dict) else str(interrupt_data or "")
        )

    return ApiResponse.ok(
        data=ChatResponse(
            thread_id=thread_id,
            response=response_text,
            interrupted=interrupted,
            interrupt_payload=interrupt_data,
        ),
        message="Agent response generated." if not interrupted else "Agent requires input.",
        request_id=request_id,
    )
