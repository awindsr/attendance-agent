"""Tests for the assembled graph — full conversation flows with fake provider."""

from __future__ import annotations

import pytest


class TestGraphRouting:
    """Verify routing functions make correct decisions."""

    def test_route_after_intent_unknown(self):
        from voyon_agent.agent.graph import _route_after_intent

        assert _route_after_intent({"intent": "unknown"}) == "clarify"

    def test_route_after_intent_known(self):
        from voyon_agent.agent.graph import _route_after_intent

        assert _route_after_intent({"intent": "present"}) == "extract_parameters"

    def test_route_after_params_missing(self):
        from voyon_agent.agent.graph import _route_after_params

        assert _route_after_params({"missing_params": ["employee_name"]}) == "clarify"

    def test_route_after_params_complete(self):
        from voyon_agent.agent.graph import _route_after_params

        assert _route_after_params({"missing_params": []}) == "select_tool"

    def test_route_after_select_write(self):
        from voyon_agent.agent.graph import _route_after_select

        assert _route_after_select({"requires_confirmation": True}) == "confirm_write"

    def test_route_after_select_read(self):
        from voyon_agent.agent.graph import _route_after_select

        assert _route_after_select({"requires_confirmation": False}) == "execute_tool"

    def test_route_after_confirm_approved(self):
        from voyon_agent.agent.graph import _route_after_confirm

        assert _route_after_confirm({"confirmed": True}) == "execute_tool"

    def test_route_after_confirm_rejected(self):
        from voyon_agent.agent.graph import _route_after_confirm

        assert _route_after_confirm({"confirmed": False}) == "generate_response"

    def test_route_after_execute_no_error(self):
        from voyon_agent.agent.graph import _route_after_execute

        assert _route_after_execute({"error": None}) == "generate_response"

    def test_route_after_execute_with_error(self):
        from voyon_agent.agent.graph import _route_after_execute

        state = {"error": {"type": "ProviderUnavailable", "retryable": True, "attempts": 1}}
        assert _route_after_execute(state) == "handle_error"
