"""Provider factory — dependency injection at its simplest.

This is the ONLY code in the system that knows both implementations exist.
Everything else depends on ``AttendanceProvider`` (the port).
"""

from __future__ import annotations

from voyon_agent.config import AppEnv, Settings
from voyon_agent.providers.base import AttendanceProvider


def build_provider(settings: Settings) -> AttendanceProvider:
    """Select the provider implementation based on ``APP_ENV``.

    - ``production`` → ``VoyonAttendanceAdapter`` (real, live API)
    - ``dev-stub`` / ``test`` → ``InMemoryAttendanceProvider`` (fake)
    """
    if settings.app_env == AppEnv.production:
        if not settings.voyon_base_url:
            raise RuntimeError(
                "VOYON_BASE_URL is required when APP_ENV=production.  "
                "Set APP_ENV=dev-stub for local development without the API."
            )
        # Import lazily to avoid pulling httpx/tenacity in test environments
        from voyon_agent.providers.voyon_adapter import VoyonAttendanceAdapter

        return VoyonAttendanceAdapter(settings)

    from voyon_agent.providers.in_memory import InMemoryAttendanceProvider

    return InMemoryAttendanceProvider()
