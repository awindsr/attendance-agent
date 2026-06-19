"""Tests for the versioned API layer — response wrapper, routes, middleware."""

from __future__ import annotations

import pytest

from voyon_agent.api.v1.response import ApiResponse


class TestApiResponse:
    """Test the unified response wrapper."""

    def test_ok_response(self):
        resp = ApiResponse.ok(data={"foo": "bar"}, message="All good", request_id="req-123")
        assert resp.success is True
        assert resp.status_code == 200
        assert resp.data == {"foo": "bar"}
        assert resp.request_id == "req-123"
        assert resp.errors is None

    def test_created_response(self):
        resp = ApiResponse.created(data={"id": 1}, request_id="req-456")
        assert resp.success is True
        assert resp.status_code == 201

    def test_error_response(self):
        resp = ApiResponse.error(
            status_code=401,
            message="Unauthorized",
            errors=["Invalid token"],
            request_id="req-789",
        )
        assert resp.success is False
        assert resp.status_code == 401
        assert resp.data is None
        assert resp.errors == ["Invalid token"]

    def test_timestamp_auto_set(self):
        resp = ApiResponse.ok(data=None)
        assert resp.timestamp is not None

    def test_serialization(self):
        resp = ApiResponse.ok(data={"count": 5}, request_id="test")
        data = resp.model_dump(mode="json")
        assert "success" in data
        assert "status_code" in data
        assert "data" in data
        assert "timestamp" in data
        assert "request_id" in data

    def test_error_no_errors_list(self):
        resp = ApiResponse.error(status_code=500, message="Internal error")
        assert resp.errors is None


class TestApiSchemas:
    """Test API request/response DTOs."""

    def test_login_request_validation(self):
        from voyon_agent.api.v1.schemas import LoginRequest

        req = LoginRequest(username="admin", password="pass123")
        assert req.username == "admin"

    def test_login_request_empty_username_fails(self):
        from voyon_agent.api.v1.schemas import LoginRequest

        with pytest.raises(Exception):  # ValidationError
            LoginRequest(username="", password="pass")

    def test_chat_request(self):
        from voyon_agent.api.v1.schemas import ChatRequest

        req = ChatRequest(query="Who is absent today?")
        assert req.thread_id is None

    def test_chat_request_with_thread(self):
        from voyon_agent.api.v1.schemas import ChatRequest

        req = ChatRequest(query="Follow up", thread_id="abc-123")
        assert req.thread_id == "abc-123"

    def test_resume_request(self):
        from voyon_agent.api.v1.schemas import ResumeRequest

        req = ResumeRequest(value={"approved": True})
        assert req.value == {"approved": True}

    def test_resume_request_string(self):
        from voyon_agent.api.v1.schemas import ResumeRequest

        req = ResumeRequest(value="Anand Kumar")
        assert req.value == "Anand Kumar"
