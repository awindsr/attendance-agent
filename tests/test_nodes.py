"""Tests for graph nodes — each node in isolation with fake provider."""

from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

from voyon_agent.agent.tools import TOOL_REGISTRY, WRITE_INTENTS


class TestSelectTool:
    """Test the deterministic select_tool node."""

    def test_present_maps_to_tool(self):
        from voyon_agent.agent.nodes import select_tool

        state = {"intent": "present", "parameters": {"on_date": "2026-06-18"}}
        result = select_tool(state)
        assert result["selected_tool"] == "present"
        assert result["requires_confirmation"] is False

    def test_absent_maps_to_tool(self):
        from voyon_agent.agent.nodes import select_tool

        state = {"intent": "absent", "parameters": {"on_date": "2026-06-18"}}
        result = select_tool(state)
        assert result["selected_tool"] == "absent"
        assert result["requires_confirmation"] is False

    def test_mark_requires_confirmation(self):
        from voyon_agent.agent.nodes import select_tool

        state = {"intent": "mark", "parameters": {"employee_name": "Anand", "on_date": "2026-06-18", "status": "absent"}}
        result = select_tool(state)
        assert result["selected_tool"] == "mark"
        assert result["requires_confirmation"] is True
        assert "idempotency_key" in result["tool_args"]

    def test_unknown_intent_no_tool(self):
        from voyon_agent.agent.nodes import select_tool

        state = {"intent": "unknown", "parameters": {}}
        result = select_tool(state)
        assert result["selected_tool"] is None

    def test_summary_maps_to_tool(self):
        from voyon_agent.agent.nodes import select_tool

        state = {"intent": "summary", "parameters": {"on_date": "2026-06-18"}}
        result = select_tool(state)
        assert result["selected_tool"] == "summary"

    def test_history_maps_to_tool(self):
        from voyon_agent.agent.nodes import select_tool

        state = {"intent": "history", "parameters": {"employee_name": "Anand", "month": 6, "year": 2026}}
        result = select_tool(state)
        assert result["selected_tool"] == "history"

    def test_search_maps_to_tool(self):
        from voyon_agent.agent.nodes import select_tool

        state = {"intent": "search", "parameters": {"employee_name": "Priya"}}
        result = select_tool(state)
        assert result["selected_tool"] == "search"


class TestToolRegistry:
    """Verify TOOL_REGISTRY covers all required intents."""

    def test_all_required_tools_registered(self):
        required = {"present", "absent", "summary", "history", "search", "mark"}
        assert required.issubset(set(TOOL_REGISTRY.keys()))

    def test_write_intents(self):
        assert WRITE_INTENTS == {"mark"}


class TestExecuteToolNode:
    """Test execute_tool with the in-memory provider."""

    @pytest.mark.asyncio
    async def test_get_present_success(self, provider):
        from voyon_agent.agent.nodes import make_execute_tool

        execute = make_execute_tool(provider)
        state = {
            "selected_tool": "present",
            "tool_args": {"on_date": date.today().isoformat()},
            "voyon_token": "test",
            "manager_employee_id": 101,
        }
        result = await execute(state)
        assert result.get("error") is None
        assert result["api_result"]["count"] >= 0

    @pytest.mark.asyncio
    async def test_get_absent_success(self, provider):
        from voyon_agent.agent.nodes import make_execute_tool

        execute = make_execute_tool(provider)
        state = {
            "selected_tool": "absent",
            "tool_args": {"on_date": date.today().isoformat()},
            "voyon_token": "test",
            "manager_employee_id": 101,
        }
        result = await execute(state)
        assert result.get("error") is None

    @pytest.mark.asyncio
    async def test_no_tool_returns_error(self, provider):
        from voyon_agent.agent.nodes import make_execute_tool

        execute = make_execute_tool(provider)
        state = {
            "selected_tool": "nonexistent",
            "tool_args": {},
            "voyon_token": "test",
        }
        result = await execute(state)
        assert result["error"]["type"] == "no_tool"


class TestHandleError:
    """Test error handling node."""

    @pytest.mark.asyncio
    async def test_retryable_error_within_limit(self):
        from voyon_agent.agent.nodes import handle_error

        state = {"error": {"type": "ProviderUnavailable", "message": "timeout", "retryable": True, "attempts": 1}}
        result = await handle_error(state)
        # Should keep error for retry
        assert "error" in result

    @pytest.mark.asyncio
    async def test_non_retryable_error_surfaces(self):
        from voyon_agent.agent.nodes import handle_error

        state = {"error": {"type": "ProviderAuthError", "message": "401", "retryable": False, "attempts": 1}}
        result = await handle_error(state)
        assert result["api_result"]["error"]  # graceful message
        assert result["error"] is None  # cleared
