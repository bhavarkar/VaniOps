"""WebSocket session manager, protocol validation, and cost/duration guards (M2)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from app.audit import AuditLogger
from app.auth import AuthPrincipal
from app.config import Settings
from app.confirmation import ConfirmationStateMachine
from app.voice_provider import VoiceProvider, VoiceProviderSession

MAX_TEXT_PROMPT_CHARS = 1000
VALID_CLIENT_MESSAGE_TYPES = frozenset({"pcm_audio", "user_turn_end", "text_prompt", "cancel"})


class ProtocolValidationError(ValueError):
    """Raised when a client WebSocket message violates size or schema rules."""


@dataclass
class SessionSlot:
    session_id: str
    operator_id: str
    started_at_monotonic: float


class SessionManager:
    """Tracks active WebSocket voice sessions and enforces concurrency limits."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._active: dict[str, SessionSlot] = {}
        self._lock = asyncio.Lock()

    @property
    def active_count(self) -> int:
        return len(self._active)

    def operator_active_count(self, operator_id: str) -> int:
        return sum(1 for slot in self._active.values() if slot.operator_id == operator_id)

    async def acquire(self, operator_id: str) -> SessionSlot:
        async with self._lock:
            if len(self._active) >= self._settings.effective_max_concurrent_sessions:
                raise RuntimeError("MAX_CONCURRENT_SESSIONS_REACHED")
            if self.operator_active_count(operator_id) >= self._settings.max_sessions_per_operator:
                raise RuntimeError("MAX_OPERATOR_SESSIONS_REACHED")
            session_id = f"sess-{uuid.uuid4().hex[:12]}"
            slot = SessionSlot(
                session_id=session_id,
                operator_id=operator_id,
                started_at_monotonic=time.monotonic(),
            )
            self._active[session_id] = slot
            return slot

    async def release(self, session_id: str) -> None:
        async with self._lock:
            self._active.pop(session_id, None)


def validate_client_message(raw_text: str, settings: Settings) -> tuple[str, Any]:
    """Validate incoming WebSocket frame size, JSON structure, and payload."""
    raw_bytes = raw_text.encode("utf-8", errors="strict")
    if len(raw_bytes) > settings.max_ws_message_bytes:
        raise ProtocolValidationError(
            f"Message exceeds maximum size of {settings.max_ws_message_bytes} bytes."
        )

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ProtocolValidationError("Invalid JSON message.") from exc

    if not isinstance(payload, dict):
        raise ProtocolValidationError("Message payload must be a JSON object.")

    mtype = payload.get("type")
    if mtype not in VALID_CLIENT_MESSAGE_TYPES:
        raise ProtocolValidationError("Unsupported message type.")

    if mtype == "pcm_audio":
        b64_data = payload.get("data")
        if not isinstance(b64_data, str) or not b64_data.strip():
            raise ProtocolValidationError("pcm_audio requires non-empty base64 'data'.")
        try:
            decoded = base64.b64decode(b64_data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ProtocolValidationError("Invalid base64 audio payload.") from exc
        if len(decoded) == 0:
            raise ProtocolValidationError("Decoded audio chunk cannot be empty.")
        if len(decoded) > settings.max_audio_chunk_bytes:
            raise ProtocolValidationError(
                f"Decoded audio chunk exceeds {settings.max_audio_chunk_bytes} bytes."
            )
        return mtype, decoded

    if mtype == "text_prompt":
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ProtocolValidationError("text_prompt requires non-empty 'text'.")
        if len(text) > MAX_TEXT_PROMPT_CHARS:
            raise ProtocolValidationError(
                f"text_prompt exceeds {MAX_TEXT_PROMPT_CHARS} characters."
            )
        return mtype, text.strip()

    return mtype, None


async def run_voice_session(
    *,
    websocket: WebSocket,
    principal: AuthPrincipal,
    slot: SessionSlot,
    settings: Settings,
    provider: VoiceProvider,
    session_manager: SessionManager,
    audit_logger: AuditLogger,
    confirmation_machine: ConfirmationStateMachine | None = None,
) -> None:
    """Run a bounded, validated voice session and guarantee cleanup."""
    provider_session: VoiceProviderSession | None = None
    messages_received = 0
    audio_bytes_received = 0
    end_reason = "client_disconnect"
    max_duration = settings.effective_max_session_duration_seconds

    audit_logger.emit(
        "ws_session_started",
        actor_id=principal.subject,
        actor_role=principal.role,
        session_id=slot.session_id,
        details={
            "max_duration_seconds": max_duration,
            "voice_provider_mode": settings.voice_provider_mode,
        },
    )

    try:
        provider_session = await provider.open_session(
            session_id=slot.session_id,
            principal=principal,
        )

        async def from_client() -> None:
            nonlocal messages_received, audio_bytes_received
            while True:
                raw = await websocket.receive_text()
                messages_received += 1
                try:
                    mtype, parsed = validate_client_message(raw, settings)
                except ProtocolValidationError as exc:
                    audit_logger.emit(
                        "ws_validation_error",
                        actor_id=principal.subject,
                        actor_role=principal.role,
                        session_id=slot.session_id,
                        details={"reason": str(exc)},
                    )
                    await websocket.send_json({
                        "type": "error",
                        "code": "INVALID_MESSAGE",
                        "message": str(exc),
                    })
                    continue

                if mtype == "pcm_audio":
                    audio_bytes_received += len(parsed)
                    await provider_session.send_audio(parsed)
                elif mtype == "text_prompt":
                    if confirmation_machine is not None:
                        confirmation_machine.record_subsequent_user_turn(slot.session_id)
                    await provider_session.send_text(parsed)
                elif mtype == "user_turn_end":
                    if confirmation_machine is not None:
                        confirmation_machine.record_subsequent_user_turn(slot.session_id)
                    await provider_session.end_turn()
                elif mtype == "cancel":
                    if confirmation_machine is not None:
                        confirmation_machine.invalidate_session(slot.session_id)
                    await provider_session.cancel()

        async def from_provider() -> None:
            async for event in provider_session.events():
                if confirmation_machine is not None:
                    ev_type = event.get("type")
                    if ev_type == "interrupted":
                        confirmation_machine.invalidate_session(slot.session_id)
                    elif ev_type == "turn_complete":
                        confirmation_machine.mark_readback_delivered(slot.session_id)
                await websocket.send_json(event)

        async def _run_pump() -> None:
            client_task = asyncio.create_task(from_client())
            provider_task = asyncio.create_task(from_provider())
            done, pending = await asyncio.wait(
                {client_task, provider_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                exc = task.exception()
                if exc is not None:
                    raise exc

        await asyncio.wait_for(_run_pump(), timeout=float(max_duration))

    except asyncio.TimeoutError:
        end_reason = "session_timeout"
        try:
            await websocket.send_json({
                "type": "error",
                "code": "SESSION_TIMEOUT",
                "message": "Session maximum duration reached.",
            })
            await websocket.close(code=1000, reason="Session timeout")
        except Exception:
            pass
    except WebSocketDisconnect:
        end_reason = "client_disconnect"
    except Exception as exc:
        end_reason = "internal_error"
        audit_logger.emit(
            "ws_session_exception",
            actor_id=principal.subject,
            actor_role=principal.role,
            session_id=slot.session_id,
            details={"exc_type": type(exc).__name__},
        )
        try:
            await websocket.send_json({
                "type": "error",
                "code": "INTERNAL_ERROR",
                "message": "An unexpected session error occurred.",
            })
            await websocket.close(code=1011, reason="Internal error")
        except Exception:
            pass
    finally:
        if confirmation_machine is not None:
            confirmation_machine.invalidate_session(slot.session_id)
        if provider_session is not None:
            try:
                await provider_session.close()
            except Exception:
                pass
        await session_manager.release(slot.session_id)
        duration_s = round(time.monotonic() - slot.started_at_monotonic, 3)
        audit_logger.emit(
            "usage_telemetry",
            actor_id=principal.subject,
            actor_role=principal.role,
            session_id=slot.session_id,
            details={
                "duration_seconds": duration_s,
                "messages_received": messages_received,
                "audio_bytes_received": audio_bytes_received,
                "voice_provider_mode": settings.voice_provider_mode,
            },
        )
        audit_logger.emit(
            "ws_session_ended",
            actor_id=principal.subject,
            actor_role=principal.role,
            session_id=slot.session_id,
            details={"reason": end_reason, "duration_seconds": duration_s},
        )
