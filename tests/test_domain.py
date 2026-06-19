"""Tests for domain models — validation, properties, enums."""

from __future__ import annotations

from datetime import date

from voyon_agent.domain.models import (
    AttendanceRecord,
    AttendanceStatus,
    AttendanceSummary,
    Employee,
    LoginResult,
    MonthlyAttendanceSummary,
)


class TestAttendanceStatus:
    """AttendanceStatus enum coverage."""

    def test_all_statuses_exist(self):
        expected = {"present", "absent", "on_leave", "half_day", "weekly_off", "holiday", "not_reported", "unknown"}
        actual = {s.value for s in AttendanceStatus}
        assert actual == expected

    def test_string_enum(self):
        assert AttendanceStatus.present == "present"
        assert str(AttendanceStatus.absent) == "AttendanceStatus.absent"


class TestEmployee:
    """Employee model validation."""

    def test_minimal_employee(self):
        emp = Employee(employee_id=101, name="Anand Kumar")
        assert emp.employee_id == 101
        assert emp.name == "Anand Kumar"
        assert emp.department is None

    def test_full_employee(self):
        emp = Employee(
            employee_id=101,
            name="Anand Kumar",
            short_name="AK",
            department="Engineering",
            designation="Developer",
            email="anand@co.com",
            employee_code="E1001",
            photo_url="https://example.com/photo.jpg",
        )
        assert emp.employee_code == "E1001"
        assert emp.photo_url is not None


class TestAttendanceRecord:
    """AttendanceRecord model validation."""

    def test_minimal_record(self):
        rec = AttendanceRecord(
            employee_id=101,
            employee_name="Anand Kumar",
            on_date=date(2026, 6, 18),
            status=AttendanceStatus.present,
        )
        assert rec.check_in is None
        assert rec.worked_hours is None

    def test_serialization(self):
        rec = AttendanceRecord(
            employee_id=101,
            employee_name="Anand",
            on_date=date(2026, 6, 18),
            status=AttendanceStatus.absent,
        )
        data = rec.model_dump(mode="json")
        assert data["status"] == "absent"
        assert data["on_date"] == "2026-06-18"


class TestAttendanceSummary:
    """AttendanceSummary model and attendance_rate property."""

    def test_attendance_rate(self):
        summary = AttendanceSummary(
            on_date=date.today(),
            total_employees=100,
            present=85,
            absent=10,
            on_leave=5,
        )
        assert summary.attendance_rate == 0.85

    def test_attendance_rate_zero_employees(self):
        summary = AttendanceSummary(on_date=date.today(), total_employees=0)
        assert summary.attendance_rate == 0.0

    def test_defaults(self):
        summary = AttendanceSummary(on_date=date.today())
        assert summary.total_employees == 0
        assert summary.present == 0
        assert summary.absent == 0


class TestLoginResult:
    """LoginResult model."""

    def test_login_result(self):
        result = LoginResult(
            token="jwt-token",
            user_id=1,
            employee_id=101,
            company_id=1,
            short_name="AK",
            username="anand",
            status=True,
            message="Valid User",
            message_code="ValidUser",
        )
        assert result.token == "jwt-token"
        assert result.employee_id == 101


class TestMonthlyAttendanceSummary:
    """MonthlyAttendanceSummary model."""

    def test_empty_daily_records(self):
        summary = MonthlyAttendanceSummary(
            employee_id=101, month=6, year=2026,
        )
        assert summary.daily_records == []
        assert summary.offered == 0.0
