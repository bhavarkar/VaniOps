"""Local prototype authentication, RBAC, and WebSocket connection tickets (M2).

Provides signed HMAC-SHA256 bearer tokens for local development, fails closed
in cloud deployment mode, and implements short-lived, single-use, origin-bound
WebSocket connection tickets for browser clients.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable, Literal

from app.config import Settings

Role = Literal["operator", "supervisor"]
VALID_ROLES: frozenset[str] = frozenset({"operator", "supervisor"})
WS_SUBPROTOCOL_BASE = "vaniops.v1"
WS_TICKET_SUBPROTOCOL_PREFIX = "vaniops-ticket."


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


@dataclass(frozen=True)
class _TicketRecord:
    principal: AuthPrincipal
    origin: str
    expires_at: float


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


def extract_ticket_from_subprotocols(header_value: str | None) -> tuple[str | None, str | None]:
    """Parse ``Sec-WebSocket-Protocol`` for ``vaniops.v1`` and ``vaniops-ticket.<ticket>``."""
    if not header_value:
        return None, None
    protocols = [part.strip() for part in header_value.split(",") if part.strip()]
    negotiated: str | None = WS_SUBPROTOCOL_BASE if WS_SUBPROTOCOL_BASE in protocols else None
    ticket: str | None = None
    for proto in protocols:
        if proto.startswith(WS_TICKET_SUBPROTOCOL_PREFIX):
            candidate = proto[len(WS_TICKET_SUBPROTOCOL_PREFIX) :].strip()
            if candidate:
                ticket = candidate
                break
    return negotiated, ticket


class ConnectionTicketStore:
    """Bounded, thread-safe, single-use WebSocket ticket store."""

    def __init__(
        self,
        *,
        ttl_seconds: int = 30,
        max_tickets: int = 100,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_tickets = max_tickets
        self._clock = clock or time.monotonic
        self._tickets: dict[str, _TicketRecord] = {}
        self._lock = threading.Lock()

    def _evict_expired_locked(self, now: float) -> None:
        expired = [key for key, rec in self._tickets.items() if rec.expires_at <= now]
        for key in expired:
            del self._tickets[key]

    def issue(self, principal: AuthPrincipal, origin: str) -> str:
        """Issue a single-use ticket bound to ``principal`` and ``origin``."""
        normalized_origin = origin.strip().rstrip("/")
        if not normalized_origin:
            raise AuthenticationError("Origin header is required to issue a WebSocket ticket.")

        now = self._clock()
        with self._lock:
            self._evict_expired_locked(now)
            if len(self._tickets) >= self._max_tickets:
                # Evict oldest entry to keep memory strictly bounded.
                oldest_key = next(iter(self._tickets))
                del self._tickets[oldest_key]
            ticket = secrets.token_urlsafe(24)
            self._tickets[ticket] = _TicketRecord(
                principal=principal,
                origin=normalized_origin,
                expires_at=now + self._ttl_seconds,
            )
            return ticket

    def consume(self, ticket: str, origin: str | None) -> AuthPrincipal:
        """Atomically consume a single-use ticket and validate its bound origin."""
        if not ticket or not origin:
            raise AuthenticationError("Missing WebSocket connection ticket or origin.")
        normalized_origin = origin.strip().rstrip("/")
        now = self._clock()
        with self._lock:
            self._evict_expired_locked(now)
            record = self._tickets.pop(ticket, None)
        if record is None:
            raise AuthenticationError("Invalid, expired, or already-used WebSocket ticket.")
        if not hmac.compare_digest(record.origin, normalized_origin):
            raise AuthenticationError("WebSocket ticket origin mismatch.")
        return record.principal

    @property
    def active_count(self) -> int:
        with self._lock:
            self._evict_expired_locked(self._clock())
            return len(self._tickets)


class AuthService:
    """Issues (in local dev mode only) and verifies bearer session tokens."""

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._clock = clock or time.time
        self._dev_secret: bytes | None = None
        self._cloud_secret: bytes | None = None
        self._demo_passcode: str | None = None
        if settings.deployment_mode == "local" and settings.allow_dev_auth:
            secret = settings.auth_secret.strip() if settings.auth_secret else secrets.token_urlsafe(32)
            self._dev_secret = secret.encode("utf-8")
        elif (
            settings.deployment_mode == "cloud"
            and settings.cloud_auth_configured
            and len(settings.auth_secret.strip()) >= 16
            and len(settings.demo_passcode.strip()) >= 8
        ):
            self._cloud_secret = settings.auth_secret.strip().encode("utf-8")
            self._demo_passcode = settings.demo_passcode.strip()

    @property
    def dev_auth_enabled(self) -> bool:
        return (
            self._settings.deployment_mode == "local"
            and self._settings.allow_dev_auth
            and self._dev_secret is not None
        )

    @property
    def cloud_demo_auth_enabled(self) -> bool:
        return (
            self._settings.deployment_mode == "cloud"
            and self._settings.cloud_auth_configured
            and self._cloud_secret is not None
            and self._demo_passcode is not None
        )

    def _sign_token(self, secret: bytes, subject: str, role: str, ttl_seconds: int | None = None) -> str:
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
        sig = hmac.new(secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return f"v1.{payload_b64}.{_b64url_encode(sig)}"

    def issue_dev_token(
        self,
        subject: str,
        role: str = "operator",
        *,
        ttl_seconds: int | None = None,
    ) -> str:
        """Issue a signed prototype token in local dev mode only."""
        if not self.dev_auth_enabled or self._dev_secret is None:
            raise AuthenticationError("Development token issuance is disabled.")
        return self._sign_token(self._dev_secret, subject, role, ttl_seconds=ttl_seconds)

    def issue_cloud_demo_token(
        self,
        subject: str,
        role: str,
        passcode: str,
        *,
        ttl_seconds: int | None = None,
    ) -> str:
        """Issue a signed session token in cloud mode after verifying Secret Manager passcode."""
        if not self.cloud_demo_auth_enabled or self._cloud_secret is None or self._demo_passcode is None:
            raise AuthenticationError("Cloud demo authentication is not configured.")
        if not passcode or not hmac.compare_digest(passcode.strip(), self._demo_passcode):
            raise AuthenticationError("Invalid demo passcode.")
        return self._sign_token(self._cloud_secret, subject, role, ttl_seconds=ttl_seconds)

    def verify_bearer_header(self, authorization_header: str | None) -> AuthPrincipal:
        """Verify an ``Authorization: Bearer <token>`` header."""
        if not authorization_header:
            raise AuthenticationError("Missing authentication credentials.")
        parts = authorization_header.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise AuthenticationError("Invalid authentication scheme.")
        return self.verify_token(parts[1].strip())

    def verify_token(self, token: str) -> AuthPrincipal:
        """Verify a signed session token. Fails closed in cloud mode unless configured."""
        if self._settings.deployment_mode == "cloud":
            if not self.cloud_demo_auth_enabled or self._cloud_secret is None:
                raise AuthenticationError("Cloud authentication verifier is not configured.")
            active_secret = self._cloud_secret
        elif self.dev_auth_enabled and self._dev_secret is not None:
            active_secret = self._dev_secret
        else:
            raise AuthenticationError("Authentication is disabled or unconfigured.")

        segments = token.split(".")
        if len(segments) != 3 or segments[0] != "v1":
            raise AuthenticationError("Invalid authentication token format.")

        _, payload_b64, sig_b64 = segments
        expected_sig = hmac.new(
            active_secret, payload_b64.encode("ascii"), hashlib.sha256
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
