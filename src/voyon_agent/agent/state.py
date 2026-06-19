"""AgentState — the typed state that flows through the LangGraph state machine.

Every node reads from and writes to this state via ``state → dict`` merges.
The ``messages`` channel uses LangGraph's ``add_messages`` reducer for
append-only message history.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

# ---------------------------------------------------------------------------
# Intent vocabulary
# ---------------------------------------------------------------------------

Intent = Literal[
    "present",   # Who is present today? (manager's team)
    "absent",    # Who is absent today? (manager's team)
    "summary",   # Team attendance summary for a date (manager's team)
    "team",      # List the caller's direct reports (the team roster)
    "daily",     # One employee's attendance for ONE date (defaults to self)
    "history",   # One employee's monthly attendance history (defaults to self)
    "search",    # Search / find an employee
    "mark",      # Mark attendance (check-in / check-out) — WRITE
    "unknown",   # Unrecognised / out-of-scope query
]

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

class AgentState(TypedDict):
    """The complete state passed between graph nodes."""

    # Conversation history (append-only via add_messages reducer)
    messages: Annotated[list[AnyMessage], add_messages]

    # The raw user query for this turn
    user_query: str

    # LLM-classified intent
    intent: Intent

    # Extracted parameters (employee_name, employee_id, on_date, month, year, etc.)
    parameters: dict[str, Any]

    # Parameters required by the intent but not yet provided
    missing_params: list[str]

    # Tool selection (deterministic from intent)
    selected_tool: str | None
    tool_args: dict[str, Any]

    # API execution result
    api_result: dict[str, Any] | None

    # Error state for graceful handling
    error: dict[str, Any] | None  # {type, message, retryable, attempts}

    # Human-in-the-loop for write operations
    requires_confirmation: bool
    confirmed: bool | None

    # Final natural-language response
    final_response: str

    # Session context (derived from the signed JWT — never client-supplied)
    voyon_token: str
    employee_id: int          # the logged-in user's own employee id ("self")
    company_id: int
    manager_employee_id: int  # = employee_id; whose team team-attendance reports
    timezone_offset: float
