"""Server-side two-phase work-order confirmation state machine (Milestone M4).

Enforces ``docs/WORK_ORDER_SAFETY_CONTRACT.md``:
- Authenticated operator binding (``operator_id``, ``session_id``).
- Immutable, SHA-256 hashed pending payload.
- Mandatory spoken read-back completion before confirmation is accepted.
- Explicit subsequent user confirmation turn (never single-turn model boolean).
- Short TTL expiration (default 45s) and immediate invalidation on barge-in/cancel.
- Idempotency key tracking to prevent duplicate work orders on retry.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Literal

Priority = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


def compute_payload_hash(
    *,
    asset_id: str,
    issue_summary: str,
    reserved_sku: str | None,
    priority: str,
) -> str:
    canonical = json.dumps(
        {
            "asset_id": asset_id.strip(),
            "issue_summary": issue_summary.strip(),
            "reserved_sku": (reserved_sku or "").strip(),
            "priority": priority.strip().upper(),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PendingWorkOrder:
    draft_id: str
    session_id: str
    operator_id: str
    asset_id: str
    issue_summary: str
    reserved_sku: str | None
    priority: Priority
    payload_hash: str
    idempotency_key: str
    created_at_mono: float
    expires_at_mono: float
    readback_delivered: bool = False
    user_turn_after_readback: bool = False


@dataclass
class ConfirmationStateMachine:
    """In-memory per-instance confirmation state machine bound to sessions."""

    ttl_seconds: float = 45.0
    _pending_by_session: dict[str, PendingWorkOrder] = field(default_factory=dict)
    _completed_idempotency: dict[str, dict] = field(default_factory=dict)

    def create_draft(
        self,
        *,
        session_id: str,
        operator_id: str,
        asset_id: str,
        issue_summary: str,
        reserved_sku: str | None = None,
        priority: Priority = "MEDIUM",
        idempotency_key: str | None = None,
        now_mono: float | None = None,
    ) -> PendingWorkOrder | dict:
        now = time.monotonic() if now_mono is None else now_mono
        idem = (idempotency_key or "").strip() or f"{session_id}:{secrets.token_hex(8)}"
        if idem in self._completed_idempotency:
            cached = dict(self._completed_idempotency[idem])
            cached["idempotent_replay"] = True
            return cached

        payload_hash = compute_payload_hash(
            asset_id=asset_id,
            issue_summary=issue_summary,
            reserved_sku=reserved_sku,
            priority=priority,
        )
        draft = PendingWorkOrder(
            draft_id=f"DRAFT-{secrets.token_hex(4).upper()}",
            session_id=session_id,
            operator_id=operator_id,
            asset_id=asset_id.strip(),
            issue_summary=issue_summary.strip(),
            reserved_sku=reserved_sku.strip() if reserved_sku else None,
            priority=priority,
            payload_hash=payload_hash,
            idempotency_key=idem,
            created_at_mono=now,
            expires_at_mono=now + self.ttl_seconds,
        )
        self._pending_by_session[session_id] = draft
        return draft

    def get_pending(self, session_id: str, *, now_mono: float | None = None) -> PendingWorkOrder | None:
        draft = self._pending_by_session.get(session_id)
        if draft is None:
            return None
        now = time.monotonic() if now_mono is None else now_mono
        if now >= draft.expires_at_mono:
            self._pending_by_session.pop(session_id, None)
            return None
        return draft

    def mark_readback_delivered(self, session_id: str, *, now_mono: float | None = None) -> PendingWorkOrder | None:
        draft = self.get_pending(session_id, now_mono=now_mono)
        if draft is None:
            return None
        updated = PendingWorkOrder(
            draft_id=draft.draft_id,
            session_id=draft.session_id,
            operator_id=draft.operator_id,
            asset_id=draft.asset_id,
            issue_summary=draft.issue_summary,
            reserved_sku=draft.reserved_sku,
            priority=draft.priority,
            payload_hash=draft.payload_hash,
            idempotency_key=draft.idempotency_key,
            created_at_mono=draft.created_at_mono,
            expires_at_mono=draft.expires_at_mono,
            readback_delivered=True,
            user_turn_after_readback=draft.user_turn_after_readback,
        )
        self._pending_by_session[session_id] = updated
        return updated

    def record_subsequent_user_turn(self, session_id: str, *, now_mono: float | None = None) -> PendingWorkOrder | None:
        draft = self.get_pending(session_id, now_mono=now_mono)
        if draft is None or not draft.readback_delivered:
            return draft
        updated = PendingWorkOrder(
            draft_id=draft.draft_id,
            session_id=draft.session_id,
            operator_id=draft.operator_id,
            asset_id=draft.asset_id,
            issue_summary=draft.issue_summary,
            reserved_sku=draft.reserved_sku,
            priority=draft.priority,
            payload_hash=draft.payload_hash,
            idempotency_key=draft.idempotency_key,
            created_at_mono=draft.created_at_mono,
            expires_at_mono=draft.expires_at_mono,
            readback_delivered=True,
            user_turn_after_readback=True,
        )
        self._pending_by_session[session_id] = updated
        return updated

    def consume_for_commit(
        self,
        *,
        session_id: str,
        operator_id: str,
        draft_id: str | None = None,
        now_mono: float | None = None,
    ) -> tuple[PendingWorkOrder | None, str | None]:
        """Validate and atomically consume a pending draft for commit.

        Returns ``(draft, None)`` on success or ``(None, error_code)`` on failure.
        """
        draft = self.get_pending(session_id, now_mono=now_mono)
        if draft is None:
            return None, "NO_PENDING_CONFIRMATION"
        if draft.operator_id != operator_id:
            return None, "OPERATOR_MISMATCH"
        if draft_id is not None and draft.draft_id != draft_id:
            return None, "DRAFT_ID_MISMATCH"
        if not draft.readback_delivered:
            return None, "READBACK_NOT_COMPLETED"
        if not draft.user_turn_after_readback:
            return None, "SUBSEQUENT_USER_CONFIRMATION_REQUIRED"

        self._pending_by_session.pop(session_id, None)
        return draft, None

    def record_committed_result(self, idempotency_key: str, result: dict) -> None:
        if len(self._completed_idempotency) >= 512:
            oldest = next(iter(self._completed_idempotency))
            self._completed_idempotency.pop(oldest, None)
        self._completed_idempotency[idempotency_key] = dict(result)

    def invalidate_session(self, session_id: str) -> bool:
        return self._pending_by_session.pop(session_id, None) is not None
