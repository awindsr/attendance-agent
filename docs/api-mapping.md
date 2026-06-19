# API Mapping Document — Voyon Attendance Agent

## Overview

This document maps the agent's internal tools to the real Voyon Folks HRMS **mobile** API endpoints. All endpoints are under the `/m/api/` prefix and require a valid JWT bearer token obtained via login. JSON is **PascalCase** throughout.

## Authentication & Identity

| Step | Endpoint | Method | Details |
|---|---|---|---|
| Login | `/m/api/Login/LoginUser` | POST | Body `{UserName, Password, UserDeviceInformation}` → `LoginReturnModel` with `Token` (JWT, HMAC-SHA256). Body may carry `StatusCode:401` while HTTP is 200 (e.g. `PasswordChangeRequired`) — both are handled. |
| Attach token | all `/m/api/*` | — | Header `Authorization: Bearer <token>` |
| Refresh | `/m/api/Login/RefreshToken` | POST | `{UserName, Token}` → new JWT |

### Identity extraction (security keystone)

The agent decodes the JWT (`security/jwt_claims.py`) to scope every query to the caller. Claim names confirmed against `Web/src/Extensions/ControllerExtension.cs::GetUserClaims`:

| JWT claim | Used as |
|---|---|
| `EmployeeId` | the caller's own employee id ("self") **and** the manager id for team queries |
| `CompanyId` | tenant id (e.g. for `mark`) |
| `TimezoneOffset` | date display offset |
| `IsEssUser`, `Role` | informational (ESS gate / role ids) |

Identity is **derived from the signed token, never from the request body** — a user cannot query another employee by spoofing an id.

## Endpoint Mapping

| Agent Intent | Tool | Voyon Endpoint | Method | Request Params | Response Model | Domain Mapping | Error Cases |
|---|---|---|---|---|---|---|---|
| **present** | `tool_get_present` → `get_present_employees` | `/m/api/Attendance/team-attendance` | GET | `employeeId` (manager=caller), `date` (ISO), `reportingType=0` | `ReturnModel { Response: TeamAttendanceSummary }` | filter `EmployeeDetails[]` → status `present` → `AttendanceRecord[]` | 502/503/504→retry, 500→VoyonApiError, 401→auth, empty team→`team_total:0` |
| **absent** | `tool_get_absent` → `get_absent_employees` | `/m/api/Attendance/team-attendance` | GET | same | same | filter status `absent`/`not_reported` | same |
| **summary** | `tool_get_summary` → `get_attendance_summary` | `/m/api/Attendance/team-attendance` | GET | same | same | `{ReportedEmployees, OnLeave, onWeeklyOff, NotReported}` → `AttendanceSummary` | same |
| **team** | `tool_list_team` → `get_team_members` | `/m/api/Attendance/team-attendance` | GET | `employeeId`(=caller), `date`, `reportingType=0` | `ReturnModel { Response.EmployeeDetails[] }` | full `EmployeeDetails[]` → `AttendanceRecord[]` (roster, unfiltered) | same; empty → "no direct reports" |
| **daily** | `tool_get_daily` → `get_daily_attendance` | `/m/api/Attendance/AttendanceBasedOnDate` | GET | `employeeId`, `date` (ISO) | `AttendanceDetailsViewModel` | `Status` + `ShiftAndAttendanceLog.AttendanceLog[]` → `AttendanceRecord` | 500→VoyonApiError |
| **history** | `tool_get_history` → `get_attendance_history` | `/m/api/Attendance/MonthlyAttendance` | GET | `employeeId`, `month` (1-12), `year` | `SummaryMonthlyAttendanceViewModel` | `MonthlyAttendance[]` → records; `AttendanceSummary` → counts | 500→VoyonApiError (see Known Issues) |
| _(resolution helper)_ | `_resolve_employee` (team tier) | `/m/api/Attendance/team-attendance` | GET | `employeeId`(=caller), `date`, `reportingType=0` | `EmployeeDetails[]` | name → id within the team roster | best-effort; falls through to search |
| **search** | `tool_search_employee` → `search_employee` | `/m/api/Employee/search-employees/{searchValue}/1` | GET | `searchValue` (path) | `List<AccessEmployeesModel>` (bare array) | `.Id`(int)=join key, `.EmployeeId`(str)=badge code, `.FullName` | empty→EmployeeNotFound, many→AmbiguousEmployee |
| **mark** (WRITE) | `tool_mark_attendance` → `mark_attendance` | `/m/api/Attendance/AttendanceLog` | POST | `AttendanceCheckInCheckOutModel` | `AttendanceReturnModel` | `{IsMarked, Message, StatusCode}` → `AttendanceMarkResult` | HITL-gated, **not retried**; 500→VoyonApiError (see Known Issues) |

> **Tool naming:** the assignment names `get_present_employees`, `get_absent_employees`, `get_attendance_summary`, `get_attendance_history`, `search_employee`. These are the port methods on `AttendanceProvider`; the graph's `TOOL_REGISTRY` exposes them keyed by intent (`present`, `absent`, `summary`, `history`, `search`), plus two extensions: `daily` (`get_daily_attendance`) and `mark` (`mark_attendance`).

## Field Mapping Detail

### Employee ID Confusion (CRITICAL)

| Voyon Field | Type | Meaning | Domain Field |
|---|---|---|---|
| `AccessEmployeesModel.Id` | int | **Numeric join key** for attendance calls | `Employee.employee_id` |
| `AccessEmployeesModel.EmployeeId` | string | Human badge/code (e.g. "E1001") | `Employee.employee_code` |
| `TeamAttendanceViewModel.EmployeeId` | int | Same numeric key | `AttendanceRecord.employee_id` |

### Status Vocabulary

**Team attendance (boolean flags)** → `on_leave` (IsLeave) · `holiday` (IsPublicHoliday) · `weekly_off` (IsWeeklyOff) · `absent` (IsAbsent) · `present` (has CheckinTime) · `not_reported` (none).

**Monthly / daily (tenant-driven `Status` codes)** → best-effort map `P/Present`, `A/Absent`, `L/Leave`, `H/Holiday`, `WO/WeeklyOff`, `HD/HalfDay`; unknown → `unknown`. Codes are tenant-data-driven (`AttendanceStatus` table), so the fallback is intentional.

### Date Handling
- **Request dates:** ISO `yyyy-MM-dd`.
- **Mark timestamp:** `CheckInCheckOutTime` serialized as `yyyy-MM-dd-HH-mm-ss` (server overrides with company-tz "now"); must be non-empty (empty → `DateTime.MinValue` server-side).
- **Response dates:** company-local via the JWT `TimezoneOffset` claim.

### Mark Request Body (current)

```json
{
  "EmployeeId": 130,
  "AttendanceDate": "2026-06-19",
  "IsCheckInorCheckOut": "CheckIn",       // EXACTLY "CheckIn" or "CheckOut"
  "CheckInCheckOutTime": "2026-06-19-09-44-28",
  "Location": "", "Comment": "", "IP": "",
  "CompanyId": 1, "UserName": "", "ShiftId": 0,
  "CheckInLatitude": 0.0, "CheckInLongitude": 0.0,
  "CheckOutLatitude": 0.0, "CheckOutLongitude": 0.0
}
```

## Data Scoping Limitations

- **`team-attendance`** returns only employees **reporting to** the supplied `employeeId` (manager-scoped, **not company-wide**). There is no company-wide "present/absent today" endpoint on the mobile API — answers are framed as "your team".
- **`search-employees`** returns only employees in the caller's **role-scoped access set**.
- **`AllActive`** is the only genuinely company-wide roster (excludes self + separated) — not currently wired.

## Error Classification (adapter)

| Condition | Typed error | Retryable | User message |
|---|---|---|---|
| Timeout / ConnectError | `ProviderUnavailable` | yes (reads) | "temporarily unreachable" |
| HTTP 502/503/504 | `ProviderUnavailable` | yes (reads) | "temporarily unreachable" |
| HTTP 500 | `VoyonApiError` | **no** | "server error… contact HR" |
| HTTP 401/403 | `ProviderAuthError` | no | "please log in again" |
| search → 0 results | `EmployeeNotFound` | no | "couldn't find that person" |
| search → many | `AmbiguousEmployee` | no | disambiguation prompt |

Writes (`POST`) are **never auto-retried** to avoid duplicate side effects. The full server response body for any 500 is logged (not shown to the user).

## Known Server-Side Issues (Voyon `Business` project — outside agent scope)

Both are deterministic Voyon bugs the agent surfaces gracefully as `VoyonApiError`:

1. **`MonthlyAttendance` NullReferenceException** — `AttendanceProvider.cs:229` does `empDetails.WorkPattern?...` but the query (`WHERE WorkPatternId != null`) returns `null` for employees with **no work pattern**, so `empDetails` itself is null. → 500 for any employee lacking a WorkPattern. *Fix:* `empDetails?.WorkPattern?...`.
2. **`AttendanceLog` SqlDateTime overflow** — `GetShiftInfoBasedOnCheckIn` returns a default shift (`date = 0001-01-01`) when the check-in time matches **no shift window** (e.g. a night-shift employee checking in during the day). That `MinValue` date becomes `AttendanceDate`; the check-in fails and the `catch` handler then crashes bulk-inserting a trace row with the `MinValue` date (SQL min is 1753). → 500. *Fix (server):* guard the unmatched-shift case and null-check the trace date. *Workaround:* check in within the assigned shift window.

## JSON Serialization

All Voyon responses use **PascalCase** (confirmed from `Startup.cs` `DefaultContractResolver`).
