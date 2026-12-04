"""Local prototype authentication and RBAC boundary for VaniOps (Milestone M1).

Provides signed HMAC-SHA256 bearer tokens for local offline development
and fails closed when cloud mode is enabled without a cloud auth verifier.
Credentials are never accepted in URL query parameters or logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Callable, Literal

from app.config import Settings

Role = Literal["operator", "supervisor"]
VALID_ROLES: frozenset[str] = frozenset({"operator", "supervisor"})


class AuthenticationError(Exception):
    """Raised when authentication fails (missing, invalid, or expired)."""


class AuthorizationError(Exception):
    """Raised when an authenticated principal lacks required role permissions."""


@dataclass(frozen=True)
class AuthPrincipal:
    subject: str
    role: Role
    issued_at: int
    expires_at: int


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def is_origin_allowed(origin: str | None, allowed_origins: tuple[str, ...]) -> bool:
    """Return True only if ``origin`` is present and in the explicit allowlist."""
    if not origin:
        return False
    normalized = origin.strip().rstrip("/")
    return normalized in allowed_origins


class AuthService:
    """Issues (in offline dev mode only) and verifies bearer session tokens."""

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._clock = clock or time.time
        if settings.offline_mode and settings.allow_dev_auth:
            secret = settings.auth_secret.strip() if settings.auth_secret else secrets.token_urlsafe(32)
            self._dev_secret: bytes | None = secret.encode("utf-8")
        else:
            self._dev_secret = None

    @property
    def dev_auth_enabled(self) -> bool:
        return (
            self._settings.offline_mode
            and self._settings.allow_dev_auth
            and self._dev_secret is not None
        )

    def issue_dev_token(
        self,
        subject: str,
        role: str = "operator",
        *,
        ttl_seconds: int | None = None,
    ) -> str:
        """Issue a signed prototype token in offline dev mode only."""
        if not self.dev_auth_enabled or self._dev_secret is None:
            raise AuthenticationError("Development token issuance is disabled.")
        clean_subject = subject.strip()
        if not clean_subject or len(clean_subject) > 64:
            raise AuthenticationError("Invalid subject identifier.")
        if role not in VALID_ROLES:
            raise AuthenticationError("Invalid role.")

        now = int(self._clock())
        ttl = self._settings.auth_token_ttl_seconds if ttl_seconds is None else ttl_seconds
        if ttl <= 0:
            raise AuthenticationError("Token TTL must be positive.")

        payload = {
            "sub": clean_subject,
            "role": role,
            "iat": now,
            "exp": now + ttl,
        }
        payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        sig = hmac.new(self._dev_secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return f"v1.{payload_b64}.{_b64url_encode(sig)}"

    def verify_bearer_header(self, authorization_header: str | None) -> AuthPrincipal:
        """Verify an ``Authorization: Bearer <token>`` header."""
        if not authorization_header:
            raise AuthenticationError("Missing authentication credentials.")
        parts = authorization_header.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise AuthenticationError("Invalid authentication scheme.")
        return self.verify_token(parts[1].strip())

    def verify_token(self, token: str) -> AuthPrincipal:
        """Verify a signed session token. Fails closed in cloud mode."""
        if not self._settings.offline_mode:
            # Cloud mode requires an external Identity Platform / Firebase / IAP verifier.
            raise AuthenticationError("Cloud authentication verifier is not configured.")
        if not self.dev_auth_enabled or self._dev_secret is None:
            raise AuthenticationError("Authentication is disabled or unconfigured.")

        segments = token.split(".")
        if len(segments) != 3 or segments[0] != "v1":
            raise AuthenticationError("Invalid authentication token format.")

        _, payload_b64, sig_b64 = segments
        expected_sig = hmac.new(
            self._dev_secret, payload_b64.encode("ascii"), hashlib.sha256
        ).digest()
        try:
            provided_sig = _b64url_decode(sig_b64)
        except Exception as exc:
            raise AuthenticationError("Invalid authentication token signature.") from exc

        if not hmac.compare_digest(expected_sig, provided_sig):
            raise AuthenticationError("Invalid authentication token signature.")

        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception as exc:
            raise AuthenticationError("Malformed authentication token payload.") from exc

        sub = payload.get("sub")
        role = payload.get("role")
        iat = payload.get("iat")
        exp = payload.get("exp")

        if not isinstance(sub, str) or not sub or role not in VALID_ROLES:
            raise AuthenticationError("Invalid authentication claims.")
        if not isinstance(iat, int) or not isinstance(exp, int):
            raise AuthenticationError("Invalid token timestamps.")

        now = int(self._clock())
        if exp <= now:
            raise AuthenticationError("Authentication token has expired.")

        return AuthPrincipal(subject=sub, role=role, issued_at=iat, expires_at=exp)


def require_role(principal: AuthPrincipal, allowed_roles: tuple[Role, ...]) -> AuthPrincipal:
    """Enforce role-based access control for an authenticated principal."""
    if principal.role not in allowed_roles:
        raise AuthorizationError("Insufficient permissions for this operation.")
    return principal
