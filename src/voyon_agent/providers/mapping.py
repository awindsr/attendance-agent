"""Anti-corruption layer — Voyon wire JSON ➜ domain models.

ALL knowledge of Voyon's field names, casing, and status vocabulary is
quarantined in this single file.  If Voyon renames a field, you fix one mapper
— not fifty call-sites.

Key mapping notes from the API audit (voyon-api-audit.md):
  - **Employee numeric ID (join key):** ``AccessEmployeesModel.Id`` (int).
    NOT ``AccessEmployeesModel.EmployeeId`` (that's the string badge code).
  - **PascalCase JSON** throughout all Voyon responses.
  - **Team attendance status** is derived from boolean flags (``IsAbsent``,
    ``IsLeave``, ``IsWeeklyOff``, ``IsPublicHoliday``).
  - **Monthly status codes** (e.g. ``P``/``A``/``L``) are tenant-data-driven,
    not a fixed enum — the mapper uses a best-effort lookup with ``unknown``
    fallback.
  - **Dates** in requests: ISO ``yyyy-MM-dd``.  In responses: company-local
    time via the token's ``TimezoneOffset`` claim.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from voyon_agent.domain.models import (
    AttendanceMarkResult,
    AttendanceRecord,
    AttendanceStatus,
    AttendanceSummary,
    Employee,
    LoginResult,
    MonthlyAttendanceSummary,
)


# ---------------------------------------------------------------------------
# Status mapping helpers
# ---------------------------------------------------------------------------

def _status_from_team_flags(row: dict[str, Any]) -> AttendanceStatus:
    """Derive status from the boolean flags on ``TeamAttendanceViewModel``.

    Priority order follows the widget enum logic in the audit (§5):
    IsLeave > IsPublicHoliday > IsWeeklyOff > IsAbsent > fallback Present.
    """
    if row.get("IsLeave"):
        return AttendanceStatus.on_leave
    if row.get("IsPublicHoliday"):
        return AttendanceStatus.holiday
    if row.get("IsWeeklyOff"):
        return AttendanceStatus.weekly_off
    if row.get("IsAbsent"):
        return AttendanceStatus.absent
    # Has check-in data → present
    if row.get("CheckinTime") or row.get("CheckOutTime"):
        return AttendanceStatus.present
    return AttendanceStatus.not_reported


_MONTHLY_STATUS_MAP: dict[str, AttendanceStatus] = {
    "P": AttendanceStatus.present,
    "Present": AttendanceStatus.present,
    "A": AttendanceStatus.absent,
    "Absent": AttendanceStatus.absent,
    "L": AttendanceStatus.on_leave,
    "Leave": AttendanceStatus.on_leave,
    "H": AttendanceStatus.holiday,
    "Holiday": AttendanceStatus.holiday,
    "WO": AttendanceStatus.weekly_off,
    "WeeklyOff": AttendanceStatus.weekly_off,
    "HD": AttendanceStatus.half_day,
    "HalfDay": AttendanceStatus.half_day,
}


def _status_from_monthly_code(code: str | None) -> AttendanceStatus:
    """Map tenant-driven status codes to our enum.

    Falls back to ``unknown`` for unrecognised codes.
    """
    if not code:
        return AttendanceStatus.unknown
    return _MONTHLY_STATUS_MAP.get(code.strip(), AttendanceStatus.unknown)


# ---------------------------------------------------------------------------
# DateTime parsing
# ---------------------------------------------------------------------------

def _parse_datetime(value: Any) -> datetime | None:
    """Safely parse a datetime string from Voyon, returning None on failure."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        # Handle common .NET serialization formats
        s = str(value).replace("T", " ").split(".")[0]
        return datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def _parse_date(value: Any) -> date:
    """Parse a date from Voyon.  Expects ISO or datetime-like strings."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return date.today()


# ---------------------------------------------------------------------------
# Model mappers
# ---------------------------------------------------------------------------

def to_login_result(raw: dict[str, Any]) -> LoginResult:
    """``LoginReturnModel`` ➜ ``LoginResult``."""
    return LoginResult(
        token=raw.get("Token", ""),
        user_id=int(raw.get("UserId", 0)),
        employee_id=raw.get("EmployeeId"),
        company_id=int(raw.get("CompanyId", 0)),
        short_name=raw.get("ShortName", ""),
        username=raw.get("UserName", ""),
        status=bool(raw.get("Status", False)),
        message=raw.get("Message", ""),
        message_code=raw.get("MessageCode", ""),
        employee_photo=raw.get("EmployeePhoto"),
    )


def team_member_to_record(row: dict[str, Any], on: date) -> AttendanceRecord:
    """``TeamAttendanceViewModel`` ➜ ``AttendanceRecord``."""
    return AttendanceRecord(
        employee_id=int(row.get("EmployeeId", 0)),
        employee_name=row.get("EmployeeName", row.get("ShortName", "")),
        on_date=on,
        status=_status_from_team_flags(row),
        check_in=_parse_datetime(row.get("CheckinTime")),
        check_out=_parse_datetime(row.get("CheckOutTime")),
        check_in_location=row.get("CheckInLocation"),
        check_out_location=row.get("CheckOutLocation"),
        worked_hours=row.get("WorkedHours"),
        shift_start=row.get("ShiftStartTime"),
        shift_end=row.get("ShiftEndTime"),
    )


def team_summary_to_summary(raw: dict[str, Any], on: date) -> AttendanceSummary:
    """``TeamAttendanceSummary`` ➜ ``AttendanceSummary``.

    ``ReportedEmployees`` = present count, ``NotReported`` = not-yet-reported,
    ``OnLeave``, ``onWeeklyOff`` (holiday + weekly-off).
    """
    present = int(raw.get("ReportedEmployees", 0))
    on_leave = int(raw.get("OnLeave", 0))
    weekly_off = int(raw.get("onWeeklyOff", 0))
    not_reported = int(raw.get("NotReported", 0))
    total = present + on_leave + weekly_off + not_reported

    return AttendanceSummary(
        on_date=on,
        total_employees=total,
        present=present,
        absent=not_reported,  # "not reported" ≈ absent in this context
        on_leave=on_leave,
        weekly_off=weekly_off,
        not_reported=not_reported,
    )


def monthly_to_records(
    raw: dict[str, Any], employee_id: int,
) -> MonthlyAttendanceSummary:
    """``SummaryMonthlyAttendanceViewModel`` ➜ ``MonthlyAttendanceSummary``."""
    summary_raw = raw.get("AttendanceSummary", {})
    monthly_list = raw.get("MonthlyAttendance", [])

    daily: list[AttendanceRecord] = []
    for day in monthly_list:
        dt = _parse_date(day.get("Date"))
        daily.append(AttendanceRecord(
            employee_id=employee_id,
            employee_name="",  # filled by caller
            on_date=dt,
            status=_status_from_monthly_code(day.get("AttendanceStatus")),
            check_in=_parse_datetime(day.get("FirstCheckInTime")),
            check_out=_parse_datetime(day.get("LastCheckOutTime")),
            worked_hours=day.get("TotalWorkedHours"),
        ))

    return MonthlyAttendanceSummary(
        employee_id=employee_id,
        month=0,  # filled by caller
        year=0,   # filled by caller
        offered=float(summary_raw.get("Offered", 0)),
        present_days=float(summary_raw.get("Present", 0)),
        leave_days=float(summary_raw.get("Leave", 0)),
        absent_days=float(summary_raw.get("Absent", 0)),
        holidays=float(summary_raw.get("Holiday", 0)),
        weekly_offs=float(summary_raw.get("WeeklyOff", 0)),
        daily_records=daily,
    )


def daily_detail_to_record(
    raw: dict[str, Any], employee_id: int, on: date, employee_name: str = "",
) -> AttendanceRecord:
    """``AttendanceDetailsViewModel`` ➜ ``AttendanceRecord`` (audit §4.2).

    The daily endpoint nests check-in/out under
    ``ShiftAndAttendanceLog.AttendanceLog`` (a list of log pairs).  We take the
    first log's check-in and the last log's check-out to bracket the day.
    """
    shift_block = raw.get("ShiftAndAttendanceLog") or {}
    logs = shift_block.get("AttendanceLog") or []
    first_log = logs[0] if logs else {}
    last_log = logs[-1] if logs else {}

    summary_block = raw.get("AttendanceSummary") or {}

    return AttendanceRecord(
        employee_id=employee_id,
        employee_name=employee_name,
        on_date=on,
        status=_status_from_monthly_code(raw.get("Status")),
        check_in=_parse_datetime(first_log.get("CheckInTime")),
        check_out=_parse_datetime(last_log.get("CheckOutTime")),
        check_in_location=first_log.get("CheckInLocation"),
        check_out_location=last_log.get("CheckOutLocation"),
        worked_hours=summary_block.get("WorkedHours"),
        shift_start=shift_block.get("ShiftStartTime"),
        shift_end=shift_block.get("ShiftEndTime"),
        day_type=raw.get("DayType"),
    )


def access_employee_to_employee(raw: dict[str, Any]) -> Employee:
    """``AccessEmployeesModel`` ➜ ``Employee``.

    CRITICAL: ``Id`` (int) is the numeric join key for attendance endpoints.
    ``EmployeeId`` (string) is the human badge code.
    """
    return Employee(
        employee_id=int(raw.get("Id", 0)),
        name=raw.get("FullName", ""),
        short_name=raw.get("ShortName"),
        department=raw.get("Department"),
        designation=raw.get("Designation"),
        email=raw.get("OfficialEmail"),
        employee_code=raw.get("EmployeeId"),  # string badge code
        photo_url=raw.get("EmployeePhoto"),
    )


def to_mark_result(raw: dict[str, Any]) -> AttendanceMarkResult:
    """``AttendanceReturnModel`` ➜ ``AttendanceMarkResult``."""
    return AttendanceMarkResult(
        is_marked=bool(raw.get("IsMarked", False)),
        message=raw.get("Message", ""),
        status_code=int(raw.get("StatusCode", 0)),
    )
