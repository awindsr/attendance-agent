"""Domain models — the agent's internal contract.

These models are independent of Voyon's wire format.  Everything upstream
(tools, nodes, graph, API) depends on these; the anti-corruption layer in
``providers/mapping.py`` converts Voyon JSON ➜ these types.

Design principle: model what the *agent* needs, not what any particular API
returns.  Extend when the real API exposes useful fields, but keep the core
stable.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class AttendanceStatus(str, Enum):
    """Normalised attendance status vocabulary.

    The Voyon API uses two distinct status systems (see audit §5):
      - Boolean flags on TeamAttendanceViewModel (IsAbsent, IsLeave, …)
      - Tenant-driven single-letter codes on MonthlyAttendanceSummaryViewModel

    The mapping layer converts both into this single enum.
    """

    present = "present"
    absent = "absent"
    on_leave = "on_leave"
    half_day = "half_day"
    weekly_off = "weekly_off"
    holiday = "holiday"
    not_reported = "not_reported"
    unknown = "unknown"


# ---------------------------------------------------------------------------
# Core models
# ---------------------------------------------------------------------------

class Employee(BaseModel):
    """An employee in the system.

    ``employee_id`` is the **numeric join key** used by attendance endpoints
    (maps to ``AccessEmployeesModel.Id`` / ``TeamAttendanceViewModel.EmployeeId``).
    ``employee_code`` is the human-readable badge/code string
    (maps to ``AccessEmployeesModel.EmployeeId`` — yes, the naming is confusing).
    """

    employee_id: int
    name: str
    short_name: str | None = None
    department: str | None = None
    designation: str | None = None
    email: str | None = None
    employee_code: str | None = None
    photo_url: str | None = None


class AttendanceRecord(BaseModel):
    """A single day's attendance for one employee."""

    employee_id: int
    employee_name: str
    on_date: date
    status: AttendanceStatus
    check_in: datetime | None = None
    check_out: datetime | None = None
    check_in_location: str | None = None
    check_out_location: str | None = None
    worked_hours: str | None = None
    shift_start: str | None = None
    shift_end: str | None = None
    day_type: str | None = None  # e.g. "Working Day", "Holiday" (from daily endpoint)


class AttendanceSummary(BaseModel):
    """Aggregate attendance counts for a single date.

    Maps to ``TeamAttendanceSummary`` from the team-attendance endpoint.
    """

    on_date: date
    total_employees: int = 0
    present: int = 0
    absent: int = 0
    on_leave: int = 0
    weekly_off: int = 0
    not_reported: int = 0

    @property
    def attendance_rate(self) -> float:
        """Fraction of employees marked present (0.0–1.0)."""
        return self.present / self.total_employees if self.total_employees else 0.0


class MonthlyAttendanceSummary(BaseModel):
    """Per-employee monthly summary with daily breakdown.

    Maps to ``SummaryMonthlyAttendanceViewModel`` from MonthlyAttendance endpoint.
    """

    employee_id: int
    employee_name: str | None = None
    month: int
    year: int
    offered: float = 0.0
    present_days: float = 0.0
    leave_days: float = 0.0
    absent_days: float = 0.0
    holidays: float = 0.0
    weekly_offs: float = 0.0
    daily_records: list[AttendanceRecord] = Field(default_factory=list)


class AttendanceMarkResult(BaseModel):
    """Result of a write (check-in / check-out) operation."""

    is_marked: bool
    message: str
    status_code: int


class LoginResult(BaseModel):
    """Result of the Voyon login API call.

    Carries the JWT and user metadata needed for subsequent calls.
    """

    token: str
    user_id: int
    employee_id: int | None = None
    company_id: int
    short_name: str
    username: str
    status: bool
    message: str
    message_code: str
    employee_photo: str | None = None
