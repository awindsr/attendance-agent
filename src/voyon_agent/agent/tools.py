"""Tool layer — thin wrappers around AttendanceProvider methods.

Each tool takes ``(provider, token, args, state)`` and returns a dict
to be stored in ``api_result``.  No HTTP, no business rules, no LLM.

Tool **selection** is deterministic (a dict lookup from intent), so we
don't need ``bind_tools`` or LLM-driven tool choice.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Callable, Coroutine

from voyon_agent.domain.errors import AmbiguousEmployee
from voyon_agent.domain.models import Employee
from voyon_agent.providers.base import AttendanceProvider

# Type alias for tool functions
ToolFn = Callable[
    [AttendanceProvider, str, dict[str, Any], dict[str, Any]],
    Coroutine[Any, Any, dict[str, Any]],
]


def _name_matches(query: str, full_name: str) -> bool:
    q = (query or "").strip().lower()
    return bool(q) and q in (full_name or "").lower()


async def _resolve_employee(
    provider: AttendanceProvider,
    token: str,
    args: dict[str, Any],
    state: dict[str, Any],
) -> tuple[int | None, str, str]:
    """Resolve the target employee for a per-employee tool (tiered).

    Precedence:
      1. self ("my/me") or the caller's own explicit id
      2. an explicit numeric id
      3. by name → **team first** (direct reports), then **org-wide** search
      4. fall back to the caller themselves

    Within a name lookup: a unique match resolves silently; multiple matches
    raise ``AmbiguousEmployee`` (handled by the execute node as a clarification).
    Returns ``(employee_id, label, scope)`` where scope is one of
    ``self|id|team|org``.
    """
    self_id = state.get("employee_id") or 0

    if args.get("is_self") and self_id:
        return int(self_id), "you", "self"

    employee_id = args.get("employee_id")
    if employee_id:
        if self_id and int(employee_id) == int(self_id):
            return int(employee_id), "you", "self"
        return int(employee_id), f"employee #{employee_id}", "id"

    name = args.get("employee_name") or args.get("employee_code")
    if name:
        # Tier 1 — the caller's own team (tightest scope, most likely intent).
        on = date.fromisoformat(args.get("on_date", date.today().isoformat()))
        mgr_id = state.get("manager_employee_id", 0)
        try:
            team = await provider.get_team_members(token, int(mgr_id), on)
        except Exception:  # noqa: BLE001 — team lookup is best-effort; fall through to org
            team = []
        team_hits = [r for r in team if _name_matches(name, r.employee_name)]
        if len(team_hits) == 1:
            return team_hits[0].employee_id, team_hits[0].employee_name, "team"
        if len(team_hits) > 1:
            raise AmbiguousEmployee([
                Employee(employee_id=r.employee_id, name=r.employee_name)
                for r in team_hits
            ])

        # Tier 2 — org-wide search (role-scoped). Raises EmployeeNotFound if 0.
        employees = await provider.search_employee(token, name)
        if len(employees) > 1:
            # Resolution needs exactly one — disambiguate.
            raise AmbiguousEmployee(employees)
        return employees[0].employee_id, employees[0].name, "org"

    if self_id:
        return int(self_id), "you", "self"

    return None, "unknown", "none"


_TEAM_SCOPE = "your direct reports (team-attendance is scoped to the people who report to you)"


async def tool_get_present(
    provider: AttendanceProvider,
    token: str,
    args: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Fetch team members who are present on the given date (manager scope)."""
    on = date.fromisoformat(args.get("on_date", date.today().isoformat()))
    mgr_id = state.get("manager_employee_id", 0)
    records = await provider.get_present_employees(token, mgr_id, on)
    result: dict[str, Any] = {
        "records": [r.model_dump(mode="json") for r in records],
        "count": len(records),
        "date": on.isoformat(),
        "scope": _TEAM_SCOPE,
    }
    if not records:
        # Distinguish "no team" from "nobody present" so the reply isn't misleading.
        summary = await provider.get_attendance_summary(token, mgr_id, on)
        result["team_total"] = summary.total_employees
    return result


async def tool_get_absent(
    provider: AttendanceProvider,
    token: str,
    args: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Fetch team members who are absent on the given date (manager scope)."""
    on = date.fromisoformat(args.get("on_date", date.today().isoformat()))
    mgr_id = state.get("manager_employee_id", 0)
    records = await provider.get_absent_employees(token, mgr_id, on)
    result: dict[str, Any] = {
        "records": [r.model_dump(mode="json") for r in records],
        "count": len(records),
        "date": on.isoformat(),
        "scope": _TEAM_SCOPE,
    }
    if not records:
        summary = await provider.get_attendance_summary(token, mgr_id, on)
        result["team_total"] = summary.total_employees
    return result


async def tool_get_summary(
    provider: AttendanceProvider,
    token: str,
    args: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Fetch team attendance summary counts for the given date (manager scope)."""
    on = date.fromisoformat(args.get("on_date", date.today().isoformat()))
    mgr_id = state.get("manager_employee_id", 0)
    summary = await provider.get_attendance_summary(token, mgr_id, on)
    payload = summary.model_dump(mode="json")
    payload["scope"] = _TEAM_SCOPE
    return payload


async def tool_list_team(
    provider: AttendanceProvider,
    token: str,
    args: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """List the caller's direct reports (full team roster, with today's status)."""
    on = date.fromisoformat(args.get("on_date", date.today().isoformat()))
    mgr_id = state.get("manager_employee_id", 0)
    records = await provider.get_team_members(token, mgr_id, on)
    return {
        "records": [r.model_dump(mode="json") for r in records],
        "count": len(records),
        "date": on.isoformat(),
        "scope": _TEAM_SCOPE,
    }


async def tool_get_daily(
    provider: AttendanceProvider,
    token: str,
    args: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Fetch ONE employee's attendance for ONE date (defaults to the caller).

    Resolves a name → id via search if a name was given without an id.
    """
    employee_id, label, scope = await _resolve_employee(provider, token, args, state)
    if not employee_id:
        return {"error": "No employee specified for the daily attendance lookup."}

    on = date.fromisoformat(args.get("on_date", date.today().isoformat()))
    record = await provider.get_daily_attendance(token, int(employee_id), on)
    return {
        "record": record.model_dump(mode="json"),
        "is_self": scope == "self",
        "off_team": scope == "org",
        "subject": label,
        "date": on.isoformat(),
    }


async def tool_get_history(
    provider: AttendanceProvider,
    token: str,
    args: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Fetch monthly attendance history for an employee (defaults to the caller).

    If only a name is provided (no employee_id), the tool calls
    ``search_employee`` first to resolve the name → ID.
    """
    employee_id, label, scope = await _resolve_employee(provider, token, args, state)
    if not employee_id:
        return {"error": "No employee specified for history lookup."}

    month = args.get("month", date.today().month)
    year = args.get("year", date.today().year)
    result = await provider.get_attendance_history(token, int(employee_id), int(month), int(year))
    payload = result.model_dump(mode="json")
    payload["is_self"] = scope == "self"
    payload["off_team"] = scope == "org"
    payload["subject"] = label
    return payload


async def tool_search_employee(
    provider: AttendanceProvider,
    token: str,
    args: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Search for an employee by name or code."""
    query = args.get("employee_name") or args.get("employee_code") or ""
    employees = await provider.search_employee(token, query)
    return {
        "employees": [e.model_dump(mode="json") for e in employees],
        "count": len(employees),
    }


async def tool_mark_attendance(
    provider: AttendanceProvider,
    token: str,
    args: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Mark check-in or check-out for an employee.

    This tool is only reached AFTER human confirmation (confirm_write node).
    """
    employee_id, _label, _scope = await _resolve_employee(provider, token, args, state)

    if not employee_id:
        return {"error": "No employee specified for marking attendance."}

    on = date.fromisoformat(args.get("on_date", date.today().isoformat()))
    # status is normalised to "check-in"/"check-out" upstream (extract_parameters).
    is_check_in = (args.get("status") or "check-in").lower() != "check-out"
    idempotency_key = args.get("idempotency_key", "")
    company_id = state.get("company_id", 0)

    result = await provider.mark_attendance(
        token=token,
        employee_id=int(employee_id),
        on=on,
        is_check_in=is_check_in,
        idempotency_key=idempotency_key,
        company_id=company_id,
    )
    return result.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Deterministic tool registry
# ---------------------------------------------------------------------------

TOOL_REGISTRY: dict[str, ToolFn] = {
    "present": tool_get_present,
    "absent": tool_get_absent,
    "summary": tool_get_summary,
    "team": tool_list_team,
    "daily": tool_get_daily,
    "history": tool_get_history,
    "search": tool_search_employee,
    "mark": tool_mark_attendance,
}

# Intents that require human confirmation before execution
WRITE_INTENTS: set[str] = {"mark"}
