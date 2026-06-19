"""AttendanceProvider — the PORT (abstract interface).

The entire application depends on this interface.  Tools, nodes, and the graph
import *only* this — they never know whether they're talking to Voyon, an
in-memory fake, or a future replacement.

Implementations:
  - ``VoyonAttendanceAdapter``       (real — runtime path)
  - ``InMemoryAttendanceProvider``   (fake — tests & dev-stub only)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from voyon_agent.domain.models import (
    AttendanceMarkResult,
    AttendanceRecord,
    AttendanceSummary,
    Employee,
    LoginResult,
    MonthlyAttendanceSummary,
)


class AttendanceProvider(ABC):
    """Boundary the application depends on — all I/O is behind this."""

    # --- Auth (session-based) ------------------------------------------------

    @abstractmethod
    async def login(self, username: str, password: str) -> LoginResult:
        """Authenticate a user and return a session token + metadata."""
        ...

    # --- Read operations -----------------------------------------------------

    @abstractmethod
    async def get_present_employees(
        self, token: str, manager_employee_id: int, on: date,
    ) -> list[AttendanceRecord]:
        """Employees marked present on the given date."""
        ...

    @abstractmethod
    async def get_absent_employees(
        self, token: str, manager_employee_id: int, on: date,
    ) -> list[AttendanceRecord]:
        """Employees marked absent on the given date."""
        ...

    @abstractmethod
    async def get_attendance_summary(
        self, token: str, manager_employee_id: int, on: date,
    ) -> AttendanceSummary:
        """Aggregate attendance counts for the given date."""
        ...

    @abstractmethod
    async def get_team_members(
        self, token: str, manager_employee_id: int, on: date,
    ) -> list[AttendanceRecord]:
        """All of a manager's direct reports for a date (the full team roster).

        Used to resolve a name to an id within the caller's team before
        falling back to an org-wide search.
        """
        ...

    @abstractmethod
    async def get_daily_attendance(
        self, token: str, employee_id: int, on: date,
    ) -> AttendanceRecord:
        """A single employee's attendance for a single date."""
        ...

    @abstractmethod
    async def get_attendance_history(
        self, token: str, employee_id: int, month: int, year: int,
    ) -> MonthlyAttendanceSummary:
        """Monthly attendance history for a single employee."""
        ...

    @abstractmethod
    async def search_employee(
        self, token: str, query: str,
    ) -> list[Employee]:
        """Search employees by name or code."""
        ...

    # --- Write operations (gated by HITL confirmation) -----------------------

    @abstractmethod
    async def mark_attendance(
        self,
        token: str,
        employee_id: int,
        on: date,
        is_check_in: bool,
        idempotency_key: str,
        location: str = "",
        comment: str = "",
        company_id: int = 0,
    ) -> AttendanceMarkResult:
        """Mark check-in or check-out for an employee."""
        ...
