"""Shared test fixtures — provider, settings, graph components."""

from __future__ import annotations

import os

import pytest

# Force test environment BEFORE any import of config
os.environ["APP_ENV"] = "test"
os.environ["AZURE_OPENAI_ENDPOINT"] = "https://test.openai.azure.com/openai/v1"
os.environ["AZURE_OPENAI_DEPLOYMENT"] = "gpt-4.1-mini"
os.environ["AZURE_AI_SCOPE"] = "https://ai.azure.com/.default"
os.environ["AZURE_OPENAI_API_KEY"] = "test-key-not-real"
os.environ["VOYON_BASE_URL"] = "https://test.voyon.example.com"


@pytest.fixture
def provider():
    """In-memory attendance provider for tests."""
    from voyon_agent.providers.in_memory import InMemoryAttendanceProvider

    return InMemoryAttendanceProvider()


@pytest.fixture
def settings():
    """Test settings."""
    from voyon_agent.config import Settings

    return Settings(
        app_env="test",
        azure_openai_endpoint="https://test.openai.azure.com/openai/v1",
        azure_openai_deployment="gpt-4.1-mini",
        azure_openai_api_key="test-key",
    )
