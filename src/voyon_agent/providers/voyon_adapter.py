"""VoyonAttendanceAdapter — the REAL adapter that talks to Voyon's mobile API.

Everything about *how* we talk to Voyon lives here:
  - Auth header construction
  - Endpoint paths and query parameters
  - Retry logic with exponential backoff
  - Timeout handling
  - HTTP error → typed error mapping

The adapter calls ``providers/mapping.py`` to convert wire JSON to domain
models.  No Voyon wire format leaks past this file.

Endpoint mapping (from voyon-api-audit.md §2):
  ┌──────────────────────────┬─────────────────────────────────────────────────┐
  │ Port method              │ Voyon endpoint                                  │
  ├──────────────────────────┼─────────────────────────────────────────────────┤
  │ login                    │ POST /m/api/Login/LoginUser                     │
  │ get_present/absent/sum.  │ GET  /m/api/Attendance/team-attendance          │
  │ get_attendance_history   │ GET  /m/api/Attendance/MonthlyAttendance        │
  │ search_employee          │ GET  /m/api/Employee/search-employees/{q}/{pg}  │
  │ mark_attendance          │ POST /m/api/Attendance/AttendanceLog            │
  └──────────────────────────┴─────────────────────────────────────────────────┘
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from voyon_agent.config import Settings
from voyon_agent.domain.errors import (
    EmployeeNotFound,
    InvalidCredentials,
    ProviderAuthError,
    ProviderUnavailable,
    VoyonApiError,
)
from voyon_agent.domain.models import (
    AttendanceMarkResult,
    AttendanceRecord,
    AttendanceStatus,
    AttendanceSummary,
    Employee,
    LoginResult,
    MonthlyAttendanceSummary,
)
from voyon_agent.providers import mapping
from voyon_agent.providers.base import AttendanceProvider

logger = logging.getLogger(__name__)


class VoyonAttendanceAdapter(AttendanceProvider):
    """Real implementation that calls the live Voyon ``/m/api`` endpoints."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.voyon_base_url or "",
            timeout=settings.voyon_timeout_seconds,
            verify=settings.voyon_verify_ssl,
        )

    async def aclose(self) -> None:
        """Shut down the HTTP client (call on app shutdown)."""
        await self._client.aclose()

    # ------------------------------------------------------------------
    # Internal HTTP helpers
    # ------------------------------------------------------------------

    def _auth_headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    @staticmethod
    def _raise_for_status(resp: httpx.Response, path: str) -> None:
        """Map an HTTP status to a typed error.

        Distinguishes *transient* infrastructure failures (502/503/504 — worth a
        retry) from *deterministic* application errors (500 — a bug or bad data
        on Voyon's side; retrying just repeats it).  The server's response body
        is logged so the real cause is diagnosable, but never surfaced raw.
        """
        sc = resp.status_code
        if sc in (401, 403):
            raise ProviderAuthError(f"Auth failed on {path}: {resp.text[:200]}")
        if sc in (502, 503, 504):
            raise ProviderUnavailable(f"Service unavailable on {path}: HTTP {sc}")
        if sc >= 500:
            # Unhandled server exception — deterministic, not retryable.
            logger.error("Voyon %s returned HTTP %s: %s", path, sc, resp.text[:500])
            raise VoyonApiError(
                message="Voyon rejected the request with a server error.",
                status_code=sc,
            )
        if sc >= 400:
            # Other client errors (404/400/...) — typed, non-retryable, never raw.
            logger.warning("Voyon %s returned HTTP %s: %s", path, sc, resp.text[:300])
            raise VoyonApiError(
                message="Voyon rejected the request.",
                status_code=sc,
            )

    @retry(
        retry=retry_if_exception_type(ProviderUnavailable),
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=0.5, max=8),
        reraise=True,
    )
    async def _get(
        self, path: str, token: str, params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """GET with retry on transient failures only."""
        try:
            resp = await self._client.get(
                path, params=params, headers=self._auth_headers(token),
            )
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            logger.warning("Voyon GET %s failed: %s", path, exc)
            raise ProviderUnavailable(str(exc)) from exc

        self._raise_for_status(resp, path)
        return resp

    async def _post(
        self,
        path: str,
        token: str,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """POST a write. Deliberately NOT auto-retried — re-sending a write that
        may have partially applied risks duplicate side effects. The HITL
        confirmation already gates the single attempt."""
        headers = self._auth_headers(token)
        if extra_headers:
            headers.update(extra_headers)
        try:
            resp = await self._client.post(
                path, json=json_body, headers=headers,
            )
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            logger.warning("Voyon POST %s failed: %s", path, exc)
            raise ProviderUnavailable(str(exc)) from exc

        self._raise_for_status(resp, path)
        return resp

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    async def login(self, username: str, password: str) -> LoginResult:
        """POST /m/api/Login/LoginUser — authenticate and get JWT.

        Per audit §1a: the response can carry StatusCode:401 in the body
        while HTTP is 200 (e.g. PasswordChangeRequired).  We check both.
        """
        body = {
            "UserName": username,
            "Password": password,
            "UserDeviceInformation": {
                "DeviceType": "AI Agent",
                "DeviceName": "VoyonAttendanceAgent",
            },
        }
        try:
            resp = await self._client.post("/m/api/Login/LoginUser", json=body)
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise ProviderUnavailable(f"Login endpoint unreachable: {exc}") from exc

        if resp.status_code == 401:
            raise InvalidCredentials("Invalid username or password (HTTP 401).")

        data = resp.json()
        body_status = data.get("StatusCode", 200)

        # Body-level auth failures (audit §1a: Locked, InvalidUser, etc.)
        if body_status == 401 or data.get("MessageCode") in (
            "InvalidUser", "Locked", "InValidPasswordPolicy",
        ):
            raise InvalidCredentials(
                data.get("Message", "Login failed"),
            )

        # Password policy warnings (HTTP 200 but body says change required)
        if data.get("MessageCode") in ("PasswordChangeRequired", "PassWordExpired"):
            raise VoyonApiError(
                message=data.get("Message", "Password action required"),
                status_code=body_status,
                message_code=data.get("MessageCode", ""),
            )

        if not data.get("Token"):
            raise InvalidCredentials("No token in login response.")

        result = mapping.to_login_result(data)
        logger.info(
            "Login successful for user %s (employee_id=%s)",
            result.username, result.employee_id,
        )
        return result

    # ------------------------------------------------------------------
    # Read — Team Attendance (present / absent / summary)
    # ------------------------------------------------------------------

    async def _fetch_team_attendance(
        self, token: str, manager_employee_id: int, on: date,
    ) -> dict[str, Any]:
        """GET /m/api/Attendance/team-attendance — shared call for
        present/absent/summary (they all hit the same endpoint).

        Per audit §4.4: ``employeeId`` is the manager whose reportees are
        listed.  ``reportingType=0`` returns all primary reporting types.
        """
        resp = await self._get(
            "/m/api/Attendance/team-attendance",
            token=token,
            params={
                "employeeId": manager_employee_id,
                "date": on.isoformat(),
                "reportingType": 0,
            },
        )
        data = resp.json()
        # Per audit §4.4: response envelope is ReturnModel { Response, ErrorCode, ... }
        return data.get("Response") or data

    async def get_present_employees(
        self, token: str, manager_employee_id: int, on: date,
    ) -> list[AttendanceRecord]:
        team_data = await self._fetch_team_attendance(token, manager_employee_id, on)
        employees = team_data.get("EmployeeDetails", [])
        records = [mapping.team_member_to_record(e, on) for e in employees]
        return [r for r in records if r.status == AttendanceStatus.present]

    async def get_absent_employees(
        self, token: str, manager_employee_id: int, on: date,
    ) -> list[AttendanceRecord]:
        team_data = await self._fetch_team_attendance(token, manager_employee_id, on)
        employees = team_data.get("EmployeeDetails", [])
        records = [mapping.team_member_to_record(e, on) for e in employees]
        return [r for r in records if r.status in (
            AttendanceStatus.absent, AttendanceStatus.not_reported,
        )]

    async def get_attendance_summary(
        self, token: str, manager_employee_id: int, on: date,
    ) -> AttendanceSummary:
        team_data = await self._fetch_team_attendance(token, manager_employee_id, on)
        return mapping.team_summary_to_summary(team_data, on)

    async def get_team_members(
        self, token: str, manager_employee_id: int, on: date,
    ) -> list[AttendanceRecord]:
        """All direct reports for the date (full roster, unfiltered)."""
        team_data = await self._fetch_team_attendance(token, manager_employee_id, on)
        employees = team_data.get("EmployeeDetails", []) if isinstance(team_data, dict) else []
        return [mapping.team_member_to_record(e, on) for e in employees]

    # ------------------------------------------------------------------
    # Read — Single-day attendance for one employee
    # ------------------------------------------------------------------

    async def get_daily_attendance(
        self, token: str, employee_id: int, on: date,
    ) -> AttendanceRecord:
        """GET /m/api/Attendance/AttendanceBasedOnDate (audit §4.2)."""
        resp = await self._get(
            "/m/api/Attendance/AttendanceBasedOnDate",
            token=token,
            params={"employeeId": employee_id, "date": on.isoformat()},
        )
        data = resp.json()
        if isinstance(data, dict) and "Response" in data and isinstance(data["Response"], dict):
            data = data["Response"]
        return mapping.daily_detail_to_record(data or {}, employee_id, on)

    # ------------------------------------------------------------------
    # Read — Monthly History
    # ------------------------------------------------------------------

    async def get_attendance_history(
        self, token: str, employee_id: int, month: int, year: int,
    ) -> MonthlyAttendanceSummary:
        """GET /m/api/Attendance/MonthlyAttendance."""
        resp = await self._get(
            "/m/api/Attendance/MonthlyAttendance",
            token=token,
            params={"employeeId": employee_id, "month": month, "year": year},
        )
        data = resp.json()
        result = mapping.monthly_to_records(data, employee_id)
        result.month = month
        result.year = year
        return result

    # ------------------------------------------------------------------
    # Read — Employee Search
    # ------------------------------------------------------------------

    async def search_employee(
        self, token: str, query: str,
    ) -> list[Employee]:
        """GET /m/api/Employee/search-employees/{searchValue}/{currentPage}.

        Per audit §4.6: returns all matches (unpaged), case-insensitive
        Contains over FullName or EmployeeId (badge code).

        Returns the full match list — the caller decides what to do with
        multiplicity (the ``search`` tool shows all; employee *resolution*
        raises ``AmbiguousEmployee`` when it needs exactly one).
        """
        q = (query or "").strip()
        if not q:
            raise EmployeeNotFound("No search term provided.")
        resp = await self._get(
            f"/m/api/Employee/search-employees/{q}/1",
            token=token,
        )
        data = resp.json()
        if not isinstance(data, list):
            data = data.get("Response", []) if isinstance(data, dict) else []

        candidates = [mapping.access_employee_to_employee(e) for e in data]
        if not candidates:
            raise EmployeeNotFound(f"No employee found matching '{query}'")
        return candidates

    # ------------------------------------------------------------------
    # Write — Mark Attendance
    # ------------------------------------------------------------------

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
        """POST /m/api/Attendance/AttendanceLog.

        Per audit §4.1: ``IsCheckInorCheckOut`` must be exactly
        ``"CheckIn"`` or ``"CheckOut"``.
        """
        # Voyon serialises the marking time as yyyy-MM-dd-HH-mm-ss (audit §5) and
        # overrides it server-side with company-tz "now"; we still send a valid,
        # non-empty value (an empty string parses to DateTime.MinValue server-side).
        now_ts = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
        body = {
            "EmployeeId": employee_id,
            "AttendanceDate": on.isoformat(),
            "IsCheckInorCheckOut": "CheckIn" if is_check_in else "CheckOut",
            "Location": location,
            "Comment": comment,
            "CompanyId": company_id,
            "IP": "",
            "CheckInCheckOutTime": now_ts,
            "UserName": "",
            "ShiftId": 0,
            "CheckInLatitude": 0.0,
            "CheckInLongitude": 0.0,
            "CheckOutLatitude": 0.0,
            "CheckOutLongitude": 0.0,
        }
        resp = await self._post(
            "/m/api/Attendance/AttendanceLog",
            token=token,
            json_body=body,
            extra_headers={"X-Idempotency-Key": idempotency_key},
        )
        data = resp.json()
        result = mapping.to_mark_result(data)
        logger.info(
            "Mark attendance result: employee=%s date=%s marked=%s msg=%s",
            employee_id, on, result.is_marked, result.message,
        )
        return result
