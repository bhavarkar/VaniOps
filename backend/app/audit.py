"""Structured audit and telemetry logging for VaniOps (Milestone M1).

Ensures sensitive credentials, bearer tokens, and raw internal stack traces
are never written to audit records or client responses.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

_REDACTED_KEYS = frozenset({"token", "authorization", "secret", "password", "api_key", "credential"})


def _sanitize_mapping(data: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in data.items():
        if key.lower() in _REDACTED_KEYS:
            cleaned[key] = "[REDACTED]"
        elif isinstance(value, dict):
            cleaned[key] = _sanitize_mapping(value)
        else:
            cleaned[key] = value
    return cleaned


@dataclass
class AuditEvent:
    event_type: str
    timestamp: str
    actor_id: str | None = None
    actor_role: str | None = None
    session_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type,
            "timestamp": self.timestamp,
            "actor_id": self.actor_id,
            "actor_role": self.actor_role,
            "session_id": self.session_id,
            "details": self.details,
        }


class AuditLogger:
    """In-memory + structured Python logger for security and usage telemetry."""

    def __init__(self, logger_name: str = "vaniops.audit") -> None:
        self._logger = logging.getLogger(logger_name)
        self.events: list[AuditEvent] = []

    def emit(
        self,
        event_type: str,
        *,
        actor_id: str | None = None,
        actor_role: str | None = None,
        session_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditEvent:
        safe_details = _sanitize_mapping(details or {})
        event = AuditEvent(
            event_type=event_type,
            timestamp=datetime.now(timezone.utc).isoformat(),
            actor_id=actor_id,
            actor_role=actor_role,
            session_id=session_id,
            details=safe_details,
        )
        self.events.append(event)
        self._logger.info(json.dumps(event.to_dict(), default=str))
        return event
