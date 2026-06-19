"""LLM structured-output schemas — Pydantic models the LLM fills via
``.with_structured_output(...)``.

This eliminates brittle string parsing.  The LLM's response is validated
against these models; if it doesn't conform, LangChain will retry
automatically (up to ``max_retries``).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from voyon_agent.agent.state import Intent


class IntentResult(BaseModel):
    """Result of intent classification."""

    intent: Intent = Field(
        description="The detected intent from the user's query.",
    )
    confidence: float = Field(
        ge=0.0, le=1.0, default=1.0,
        description="Confidence score (0.0–1.0) for the classified intent.",
    )


class ExtractedParameters(BaseModel):
    """Entities and parameters extracted from the user's query."""

    is_self: bool = Field(
        default=False,
        description=(
            "TRUE if the user is asking about THEMSELVES — first-person references "
            "like 'me', 'my', 'I', 'myself', 'mine'. When true, do NOT also fill "
            "employee_name; the system resolves the caller's own identity."
        ),
    )
    employee_name: str | None = Field(
        default=None,
        description="Another employee's name mentioned in the query, if any (NOT the caller themselves).",
    )
    employee_id: int | None = Field(
        default=None,
        description="Employee numeric ID if explicitly mentioned.",
    )
    employee_code: str | None = Field(
        default=None,
        description="Employee badge/code if explicitly mentioned (e.g. E1042).",
    )
    on_date: str | None = Field(
        default=None,
        description="Target date in ISO format (yyyy-MM-dd).  Resolve relative dates: 'today' → actual date, 'yesterday' → actual date.",
    )
    month: int | None = Field(
        default=None, ge=1, le=12,
        description="Target month (1–12) for history queries.",
    )
    year: int | None = Field(
        default=None, ge=2000, le=2100,
        description="Target year for history queries.",
    )
    status: str | None = Field(
        default=None,
        description="Attendance status for mark intent (e.g. 'absent', 'present', 'check-in', 'check-out').",
    )
    missing: list[str] = Field(
        default_factory=list,
        description=(
            "List of parameter names that are REQUIRED for the detected intent "
            "but were NOT found in the query.  E.g. ['employee_name', 'month'] "
            "for a history query without an employee or date range."
        ),
    )
