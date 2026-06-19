"""InMemoryAttendanceProvider — test double for dev/tests.

Selected ONLY when ``APP_ENV != production``.  Implements the same port from
an in-memory dataset so you can build and test the graph, nodes, HITL, and
API without hitting the network.

This is NOT mock data in the delivered runtime — see README for the clear
distinction.
"""

from __future__ import annotations

from datetime import date, datetime

import jwt

from voyon_agent.domain.errors import EmployeeNotFound
from voyon_agent.domain.models import (
    AttendanceMarkResult,
    AttendanceRecord,
    AttendanceStatus,
    AttendanceSummary,
    Employee,
    LoginResult,
    MonthlyAttendanceSummary,
)
from voyon_agent.providers.base import AttendanceProvider

# ---------------------------------------------------------------------------
# Fixture data
# ---------------------------------------------------------------------------

# Fixture roster uses REAL employee names from the target Voyon tenant.
# "Greeshma" deliberately appears twice (different departments) to exercise the
# ambiguous-employee / disambiguation path, mirroring the live instance.
_EMPLOYEES: list[Employee] = [
    Employee(employee_id=101, name="Greeshma", short_name="G", department="Business Analyst", designation="Analyst", email="greeshma1@company.com", employee_code="E1001"),
    Employee(employee_id=102, name="Greeshma", short_name="G", department="ByCycle", designation="Engineer", email="greeshma2@company.com", employee_code="E1002"),
    Employee(employee_id=103, name="Niya Thomas", short_name="NT", department="HR", designation="HR Manager", email="niya@company.com", employee_code="E1003"),
    Employee(employee_id=104, name="Devaprakash", short_name="DP", department="Marketing", designation="Marketing Lead", email="deva@company.com", employee_code="E1004"),
    Employee(employee_id=105, name="Kanchana", short_name="KA", department="Finance", designation="Analyst", email="kanchana@company.com", employee_code="E1005"),
    Employee(employee_id=106, name="PPPPPPPP Khan", short_name="PK", department="Engineering", designation="Tech Lead", email="pkhan@company.com", employee_code="E1006"),
]

def _today_records() -> list[AttendanceRecord]:
    """Generate realistic attendance records for today."""
    today = date.today()
    return [
        AttendanceRecord(employee_id=101, employee_name="Greeshma", on_date=today, status=AttendanceStatus.present, check_in=datetime(today.year, today.month, today.day, 9, 0), worked_hours="8:00"),
        AttendanceRecord(employee_id=102, employee_name="Greeshma", on_date=today, status=AttendanceStatus.present, check_in=datetime(today.year, today.month, today.day, 9, 15), worked_hours="7:45"),
        AttendanceRecord(employee_id=103, employee_name="Niya Thomas", on_date=today, status=AttendanceStatus.on_leave),
        AttendanceRecord(employee_id=104, employee_name="Devaprakash", on_date=today, status=AttendanceStatus.absent),
        AttendanceRecord(employee_id=105, employee_name="Kanchana", on_date=today, status=AttendanceStatus.present, check_in=datetime(today.year, today.month, today.day, 8, 45), worked_hours="8:15"),
        AttendanceRecord(employee_id=106, employee_name="PPPPPPPP Khan", on_date=today, status=AttendanceStatus.present, check_in=datetime(today.year, today.month, today.day, 9, 30), worked_hours="7:30"),
    ]


class InMemoryAttendanceProvider(AttendanceProvider):
    """Fake provider for tests and local dev.  Never wired into production."""

    def __init__(self) -> None:
        self._employees = list(_EMPLOYEES)
        self._records = _today_records()
        self._marks: list[AttendanceMarkResult] = []

    # --- Auth ----------------------------------------------------------------

    async def login(self, username: str, password: str) -> LoginResult:
        """Always succeeds in dev mode.

        Returns a *real* (unsigned) JWT carrying the same claim names Voyon uses
        so the identity-extraction path in the API layer works unchanged in dev.
        """
        token = jwt.encode(
            {
                "EmployeeId": "106",      # PPPPPPPP Khan — the manager whose team the fixtures model
                "CompanyId": "1",
                "UserInternalId": "1",
                "UserId": username,
                "TimezoneOffset": "5.5",
                "IsEssUser": "true",
                "Role": "3",
            },
            "dev-stub-secret-key-only-not-used-for-verification",
            algorithm="HS256",
        )
        return LoginResult(
            token=token,
            user_id=1,
            employee_id=106,
            company_id=1,
            short_name="DevUser",
            username=username,
            status=True,
            message="Valid User",
            message_code="ValidUser",
        )

    # --- Reads ---------------------------------------------------------------

    async def get_present_employees(
        self, token: str, manager_employee_id: int, on: date,
    ) -> list[AttendanceRecord]:
        return [r for r in self._records if r.status == AttendanceStatus.present and r.on_date == on]

    async def get_absent_employees(
        self, token: str, manager_employee_id: int, on: date,
    ) -> list[AttendanceRecord]:
        return [
            r for r in self._records
            if r.status in (AttendanceStatus.absent, AttendanceStatus.not_reported)
            and r.on_date == on
        ]

    async def get_attendance_summary(
        self, token: str, manager_employee_id: int, on: date,
    ) -> AttendanceSummary:
        day_records = [r for r in self._records if r.on_date == on]
        return AttendanceSummary(
            on_date=on,
            total_employees=len(day_records),
            present=sum(1 for r in day_records if r.status == AttendanceStatus.present),
            absent=sum(1 for r in day_records if r.status == AttendanceStatus.absent),
            on_leave=sum(1 for r in day_records if r.status == AttendanceStatus.on_leave),
            weekly_off=sum(1 for r in day_records if r.status in (AttendanceStatus.weekly_off, AttendanceStatus.holiday)),
            not_reported=sum(1 for r in day_records if r.status == AttendanceStatus.not_reported),
        )

    async def get_team_members(
        self, token: str, manager_employee_id: int, on: date,
    ) -> list[AttendanceRecord]:
        return [r for r in self._records if r.on_date == on]

    async def get_daily_attendance(
        self, token: str, employee_id: int, on: date,
    ) -> AttendanceRecord:
        rec = next(
            (r for r in self._records if r.employee_id == employee_id and r.on_date == on),
            None,
        )
        if rec is not None:
            return rec
        emp = next((e for e in self._employees if e.employee_id == employee_id), None)
        return AttendanceRecord(
            employee_id=employee_id,
            employee_name=emp.name if emp else "",
            on_date=on,
            status=AttendanceStatus.not_reported,
        )

    async def get_attendance_history(
        self, token: str, employee_id: int, month: int, year: int,
    ) -> MonthlyAttendanceSummary:
        daily = [r for r in self._records if r.employee_id == employee_id]
        emp = next((e for e in self._employees if e.employee_id == employee_id), None)
        return MonthlyAttendanceSummary(
            employee_id=employee_id,
            employee_name=emp.name if emp else "",
            month=month,
            year=year,
            offered=22.0,
            present_days=float(sum(1 for r in daily if r.status == AttendanceStatus.present)),
            leave_days=float(sum(1 for r in daily if r.status == AttendanceStatus.on_leave)),
            absent_days=float(sum(1 for r in daily if r.status == AttendanceStatus.absent)),
            holidays=2.0,
            weekly_offs=4.0,
            daily_records=daily,
        )

    async def search_employee(
        self, token: str, query: str,
    ) -> list[Employee]:
        q = (query or "").strip().lower()
        if not q:
            raise EmployeeNotFound("No search term provided.")
        matches = [
            e for e in self._employees
            if q in e.name.lower() or (e.employee_code and q in e.employee_code.lower())
        ]
        if not matches:
            raise EmployeeNotFound(f"No employee found matching '{query}'")
        # Return all matches; the resolver raises AmbiguousEmployee when it needs
        # exactly one (e.g. for daily/history/mark). "Greeshma" matches two here.
        return matches

    # --- Write ---------------------------------------------------------------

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
        result = AttendanceMarkResult(
            is_marked=True,
            message="Attendance Marked",
            status_code=200,
        )
        self._marks.append(result)
        return result
