"""Tests for Human-in-the-Loop flows — clarification and write confirmation."""

from __future__ import annotations

from datetime import date

import pytest

from voyon_agent.domain.errors import AmbiguousEmployee
from voyon_agent.domain.models import Employee


class TestHITLClarification:
    """Verify clarification triggers and message formatting."""

    @pytest.mark.asyncio
    async def test_ambiguous_employee_triggers_clarification(self, provider):
        """Searching 'Anand' should raise AmbiguousEmployee (two fixtures match)."""
        with pytest.raises(AmbiguousEmployee) as exc_info:
            await provider.search_employee("test-token", "Anand")
        assert len(exc_info.value.candidates) == 2

    @pytest.mark.asyncio
    async def test_exact_match_no_clarification(self, provider):
        """Searching 'Priya Nair' should return exactly one match."""
        results = await provider.search_employee("test-token", "Priya Nair")
        assert len(results) == 1
        assert results[0].name == "Priya Nair"

    @pytest.mark.asyncio
    async def test_employee_not_found(self, provider):
        """Searching a non-existent name should raise EmployeeNotFound."""
        from voyon_agent.domain.errors import EmployeeNotFound

        with pytest.raises(EmployeeNotFound):
            await provider.search_employee("test-token", "Nonexistent Person")


class TestHITLWriteConfirmation:
    """Verify write operations respect confirmation status."""

    @pytest.mark.asyncio
    async def test_mark_attendance_succeeds(self, provider):
        """With confirmation, mark should succeed."""
        result = await provider.mark_attendance(
            token="test-token",
            employee_id=101,
            on=date.today(),
            is_check_in=True,
            idempotency_key="test-key-001",
        )
        assert result.is_marked is True
        assert result.message == "Attendance Marked"

    def test_rejected_confirmation_skips_execute(self):
        """When confirmed=False, the graph should route to generate_response, not execute."""
        from voyon_agent.agent.graph import _route_after_confirm

        assert _route_after_confirm({"confirmed": False}) == "generate_response"

    def test_approved_confirmation_proceeds(self):
        """When confirmed=True, the graph should proceed to execute_tool."""
        from voyon_agent.agent.graph import _route_after_confirm

        assert _route_after_confirm({"confirmed": True}) == "execute_tool"


class TestWriteIdempotency:
    """Verify idempotency key generation for write operations."""

    def test_mark_intent_gets_idempotency_key(self):
        from voyon_agent.agent.nodes import select_tool

        state = {"intent": "mark", "parameters": {"employee_name": "Anand", "on_date": "2026-06-18", "status": "check-in"}}
        result = select_tool(state)
        assert "idempotency_key" in result["tool_args"]
        assert len(result["tool_args"]["idempotency_key"]) > 0

    def test_read_intent_no_idempotency_key(self):
        from voyon_agent.agent.nodes import select_tool

        state = {"intent": "present", "parameters": {"on_date": "2026-06-18"}}
        result = select_tool(state)
        assert "idempotency_key" not in result["tool_args"]
