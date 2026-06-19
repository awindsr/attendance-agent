"""JWT claim extraction — bind the agent's identity to the Voyon token.

SECURITY KEYSTONE
-----------------
Every attendance query is scoped to *who the caller is*: their ``EmployeeId``
(for "my attendance" and as the manager id for team queries) and their
``CompanyId``.  These MUST come from the signed Voyon JWT — never from a
client-supplied field — otherwise a user could request another employee's
data by spoofing an id in the request body.

The Voyon mobile JWT (audit §1c, confirmed in ``ControllerExtension.GetUserClaims``)
carries these custom claims:

  | Claim key        | Meaning                                  |
  |------------------|------------------------------------------|
  | ``EmployeeId``   | numeric employee id (join key)           |
  | ``CompanyId``    | tenant / company id                      |
  | ``UserInternalId``| internal Users.Id                       |
  | ``UserId``       | login user id (string)                   |
  | ``TimezoneOffset``| decimal hours offset for date display   |
  | ``IsEssUser``    | "true" for self-service accounts         |
  | ``Role`` / ClaimTypes.Role | CSV of integer role ids        |

We decode (not re-validate) the token: Voyon re-validates the signature on
*every* downstream call, so a forged/altered token fails there regardless.
Decoding here only reads the identity the same call will be scoped to, keeping
the agent self-consistent with the upstream authorization.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

import jwt

logger = logging.getLogger(__name__)

# Standard .NET role claim URI (ClaimTypes.Role) — Voyon also emits a short "Role".
_ROLE_CLAIM_URI = "http://schemas.microsoft.com/ws/2008/06/identity/claims/role"


class InvalidSessionToken(Exception):
    """The bearer token could not be decoded into a usable identity."""


@dataclass(frozen=True)
class SessionIdentity:
    """The authenticated caller's identity, derived solely from the JWT."""

    employee_id: int
    company_id: int
    user_internal_id: int = 0
    user_id: str = ""
    timezone_offset: float = 0.0
    is_ess_user: bool = False
    roles: list[int] = field(default_factory=list)


def _to_int(value: object) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def _to_float(value: object) -> float:
    if value is None:
        return 0.0
    try:
        return float(Decimal(str(value).strip()))
    except (InvalidOperation, ValueError):
        return 0.0


def _parse_roles(raw: object) -> list[int]:
    if not raw:
        return []
    out: list[int] = []
    for part in str(raw).split(","):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out


def extract_identity(token: str) -> SessionIdentity:
    """Decode the Voyon JWT and return the caller's :class:`SessionIdentity`.

    Raises
    ------
    InvalidSessionToken
        If the token is missing, malformed, or carries no ``EmployeeId``.
    """
    if not token or not token.strip():
        raise InvalidSessionToken("No bearer token provided.")

    try:
        # Signature is enforced upstream by Voyon on every data call; we only
        # need the claims to scope the agent to the same identity.
        claims = jwt.decode(
            token,
            options={"verify_signature": False, "verify_exp": False},
        )
    except jwt.PyJWTError as exc:
        raise InvalidSessionToken(f"Malformed session token: {exc}") from exc

    employee_id = _to_int(claims.get("EmployeeId"))
    company_id = _to_int(claims.get("CompanyId"))

    if employee_id <= 0:
        # Without an employee id we cannot scope any attendance query safely.
        raise InvalidSessionToken(
            "Session token has no EmployeeId claim; cannot scope attendance access."
        )

    roles = _parse_roles(claims.get("Role") or claims.get(_ROLE_CLAIM_URI))
    is_ess = str(claims.get("IsEssUser", "")).strip().lower() == "true"

    identity = SessionIdentity(
        employee_id=employee_id,
        company_id=company_id,
        user_internal_id=_to_int(claims.get("UserInternalId")),
        user_id=str(claims.get("UserId", "")),
        timezone_offset=_to_float(claims.get("TimezoneOffset")),
        is_ess_user=is_ess,
        roles=roles,
    )
    logger.debug(
        "Decoded session identity: employee_id=%s company_id=%s ess=%s",
        identity.employee_id, identity.company_id, identity.is_ess_user,
    )
    return identity
