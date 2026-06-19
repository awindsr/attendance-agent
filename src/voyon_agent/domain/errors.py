"""Typed error taxonomy for the provider/tool layer.

The orchestration layer branches on *meaning* (``retryable``, error subclass),
never on HTTP status codes or string matching.  This makes the graph logic
deterministic and testable.

Important distinction: an empty result (e.g. nobody absent today) is a
**successful outcome** (empty list), not a failure.  Only ``AttendanceError``
subclasses represent failures.
"""

from __future__ import annotations

from voyon_agent.domain.models import Employee


class AttendanceError(Exception):
    """Base for all provider-layer failures."""

    retryable: bool = False

    def __init__(self, message: str = "") -> None:
        self.message = message
        super().__init__(message)


class ProviderUnavailable(AttendanceError):
    """5xx, timeout, or connection refused — safe to retry with backoff."""

    retryable = True


class ProviderAuthError(AttendanceError):
    """401/403 — configuration or credential problem, not transient."""

    retryable = False


class EmployeeNotFound(AttendanceError):
    """Employee lookup returned zero results — a valid but empty outcome.

    Surfaced to the user as "I couldn't find that person", not as an error.
    """

    retryable = False


class AmbiguousEmployee(AttendanceError):
    """Employee search returned >1 match — triggers clarification.

    Carries the candidate list so the clarification node can present options.
    """

    retryable = False

    def __init__(self, candidates: list[Employee]) -> None:
        self.candidates = candidates
        names = ", ".join(c.name for c in candidates[:5])
        super().__init__(f"Multiple employees matched: {names}")


class WriteRejected(AttendanceError):
    """Human-in-the-loop rejected a write operation."""

    retryable = False


class InvalidCredentials(AttendanceError):
    """Login failed — invalid username/password or account locked."""

    retryable = False


class VoyonApiError(AttendanceError):
    """Generic Voyon API error with status details from the response body."""

    retryable = False

    def __init__(self, message: str = "", status_code: int = 0, message_code: str = "") -> None:
        self.status_code = status_code
        self.message_code = message_code
        super().__init__(message)
