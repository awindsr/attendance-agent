"""Contract tests for the anti-corruption layer (mapping.py).

Given representative Voyon response JSON (PascalCase), assert the mappers
produce correct domain models.  These are the tests you run FIRST when the
real API arrives — update the fixtures with real sample responses.
"""

from __future__ import annotations

from datetime import date

from voyon_agent.domain.models import AttendanceStatus
from voyon_agent.providers.mapping import (
    access_employee_to_employee,
    monthly_to_records,
    team_member_to_record,
    team_summary_to_summary,
    to_login_result,
    to_mark_result,
)


class TestLoginMapping:
    """LoginReturnModel → LoginResult."""

    def test_successful_login(self):
        raw = {
            "Token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
            "UserId": 42,
            "EmployeeId": 101,
            "CompanyId": 1,
            "ShortName": "AK",
            "UserName": "anand",
            "Status": True,
            "StatusCode": 200,
            "Message": "Valid User",
            "MessageCode": "ValidUser",
            "EmployeePhoto": "/photos/101.jpg",
        }
        result = to_login_result(raw)
        assert result.token.startswith("eyJ")
        assert result.user_id == 42
        assert result.employee_id == 101
        assert result.company_id == 1
        assert result.short_name == "AK"
        assert result.message_code == "ValidUser"


class TestTeamMemberMapping:
    """TeamAttendanceViewModel → AttendanceRecord."""

    def test_present_employee(self):
        raw = {
            "EmployeeId": 101,
            "EmployeeName": "Anand Kumar",
            "ShortName": "AK",
            "IsAbsent": False,
            "IsLeave": False,
            "IsWeeklyOff": False,
            "IsPublicHoliday": False,
            "CheckinTime": "2026-06-18T09:00:00",
            "CheckOutTime": "2026-06-18T18:00:00",
            "WorkedHours": "8:00",
            "ShiftStartTime": "09:00",
            "ShiftEndTime": "18:00",
            "CheckInLocation": "Office HQ",
            "CheckOutLocation": "Office HQ",
        }
        record = team_member_to_record(raw, date(2026, 6, 18))
        assert record.employee_id == 101
        assert record.employee_name == "Anand Kumar"
        assert record.status == AttendanceStatus.present
        assert record.check_in is not None
        assert record.worked_hours == "8:00"

    def test_absent_employee(self):
        raw = {
            "EmployeeId": 104,
            "EmployeeName": "Rahul Verma",
            "IsAbsent": True,
            "IsLeave": False,
            "IsWeeklyOff": False,
            "IsPublicHoliday": False,
        }
        record = team_member_to_record(raw, date(2026, 6, 18))
        assert record.status == AttendanceStatus.absent

    def test_on_leave_employee(self):
        raw = {
            "EmployeeId": 103,
            "EmployeeName": "Priya Nair",
            "IsAbsent": False,
            "IsLeave": True,
            "IsWeeklyOff": False,
            "IsPublicHoliday": False,
        }
        record = team_member_to_record(raw, date(2026, 6, 18))
        assert record.status == AttendanceStatus.on_leave

    def test_weekly_off(self):
        raw = {
            "EmployeeId": 107,
            "EmployeeName": "Deepa Menon",
            "IsAbsent": False,
            "IsLeave": False,
            "IsWeeklyOff": True,
            "IsPublicHoliday": False,
        }
        record = team_member_to_record(raw, date(2026, 6, 18))
        assert record.status == AttendanceStatus.weekly_off

    def test_holiday(self):
        raw = {
            "EmployeeId": 107,
            "EmployeeName": "Deepa Menon",
            "IsAbsent": False,
            "IsLeave": False,
            "IsWeeklyOff": False,
            "IsPublicHoliday": True,
        }
        record = team_member_to_record(raw, date(2026, 6, 18))
        assert record.status == AttendanceStatus.holiday

    def test_leave_takes_priority_over_absent(self):
        """If both IsLeave and IsAbsent are true, leave wins."""
        raw = {
            "EmployeeId": 103,
            "EmployeeName": "Priya",
            "IsAbsent": True,
            "IsLeave": True,
            "IsWeeklyOff": False,
            "IsPublicHoliday": False,
        }
        record = team_member_to_record(raw, date(2026, 6, 18))
        assert record.status == AttendanceStatus.on_leave


class TestTeamSummaryMapping:
    """TeamAttendanceSummary → AttendanceSummary."""

    def test_summary_counts(self):
        raw = {
            "ReportedEmployees": 5,
            "OnLeave": 1,
            "onWeeklyOff": 1,
            "NotReported": 1,
        }
        summary = team_summary_to_summary(raw, date(2026, 6, 18))
        assert summary.present == 5
        assert summary.on_leave == 1
        assert summary.weekly_off == 1
        assert summary.not_reported == 1
        assert summary.total_employees == 8  # 5+1+1+1

    def test_empty_team(self):
        raw = {}
        summary = team_summary_to_summary(raw, date(2026, 6, 18))
        assert summary.total_employees == 0
        assert summary.attendance_rate == 0.0


class TestEmployeeMapping:
    """AccessEmployeesModel → Employee.

    CRITICAL: ``Id`` (int) is the join key, NOT ``EmployeeId`` (string badge code).
    """

    def test_employee_id_mapping(self):
        raw = {
            "Id": 101,
            "FullName": "Anand Kumar",
            "ShortName": "AK",
            "EmployeeId": "E1001",  # this is the BADGE CODE, not join key
            "Department": "Engineering",
            "Designation": "Developer",
            "OfficialEmail": "anand@co.com",
            "EmployeePhoto": "/photos/101.jpg",
        }
        emp = access_employee_to_employee(raw)
        assert emp.employee_id == 101  # join key from Id
        assert emp.employee_code == "E1001"  # badge from EmployeeId
        assert emp.name == "Anand Kumar"
        assert emp.department == "Engineering"

    def test_missing_optional_fields(self):
        raw = {"Id": 102, "FullName": "Test User"}
        emp = access_employee_to_employee(raw)
        assert emp.employee_id == 102
        assert emp.department is None


class TestMonthlyMapping:
    """SummaryMonthlyAttendanceViewModel → MonthlyAttendanceSummary."""

    def test_monthly_with_daily_records(self):
        raw = {
            "MonthlyAttendance": [
                {
                    "Date": "2026-06-01T00:00:00",
                    "AttendanceStatus": "P",
                    "FirstCheckInTime": "09:00",
                    "LastCheckOutTime": "18:00",
                    "TotalWorkedHours": "8:00",
                },
                {
                    "Date": "2026-06-02T00:00:00",
                    "AttendanceStatus": "A",
                    "FirstCheckInTime": None,
                    "LastCheckOutTime": None,
                    "TotalWorkedHours": None,
                },
            ],
            "AttendanceSummary": {
                "Offered": 22,
                "Present": 18,
                "Leave": 2,
                "Absent": 1,
                "Holiday": 1,
                "WeeklyOff": 0,
            },
        }
        result = monthly_to_records(raw, employee_id=101)
        assert len(result.daily_records) == 2
        assert result.daily_records[0].status == AttendanceStatus.present
        assert result.daily_records[1].status == AttendanceStatus.absent
        assert result.present_days == 18.0
        assert result.absent_days == 1.0


class TestMarkResultMapping:
    """AttendanceReturnModel → AttendanceMarkResult."""

    def test_successful_mark(self):
        raw = {"IsMarked": True, "Message": "Attendance Marked", "StatusCode": 200}
        result = to_mark_result(raw)
        assert result.is_marked is True
        assert result.message == "Attendance Marked"

    def test_failed_mark(self):
        raw = {"IsMarked": False, "Message": "Pre checkout pending", "StatusCode": 400}
        result = to_mark_result(raw)
        assert result.is_marked is False
