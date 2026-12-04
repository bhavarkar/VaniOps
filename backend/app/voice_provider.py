"""Voice provider abstraction for VaniOps (Milestone M1).

Provides an offline mock voice provider for local development/testing and a
disabled-by-default Vertex Live adapter that refuses live connections in M1.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any, AsyncIterator, Protocol

from app.config import AUTHORIZED_GCP_PROJECT_ID, ConfigurationError, Settings


class VoiceProviderSession(Protocol):
    """Per-connection bidirectional voice provider session."""

    async def send_audio(self, pcm_bytes: bytes) -> None:
        ...

    async def send_text(self, text: str) -> None:
        ...

    async def end_turn(self) -> None:
        ...

    async def cancel(self) -> None:
        ...

    def events(self) -> AsyncIterator[dict[str, Any]]:
        ...

    async def close(self) -> None:
        ...


class VoiceProvider(Protocol):
    """Factory for voice provider sessions."""

    async def open_session(self, *, session_id: str) -> VoiceProviderSession:
        ...


class OfflineMockVoiceSession:
    """In-memory deterministic voice session for offline tests and local dev."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._closed = False
        self.audio_chunks_received = 0
        self.audio_bytes_received = 0

    async def send_audio(self, pcm_bytes: bytes) -> None:
        if self._closed:
            return
        self.audio_chunks_received += 1
        self.audio_bytes_received += len(pcm_bytes)

    async def send_text(self, text: str) -> None:
        if self._closed:
            return
        await self._queue.put({
            "type": "transcript",
            "role": "agent",
            "text": f"[offline-mock] Received: {text}",
            "synthetic": True,
            "simulated": True,
        })
        silence_pcm = base64.b64encode(b"\x00" * 64).decode("ascii")
        await self._queue.put({
            "type": "audio_out",
            "data": silence_pcm,
            "synthetic": True,
            "simulated": True,
        })

    async def end_turn(self) -> None:
        if self._closed:
            return
        await self._queue.put({
            "type": "transcript",
            "role": "agent",
            "text": "[offline-mock] Turn acknowledged.",
            "synthetic": True,
            "simulated": True,
        })

    async def cancel(self) -> None:
        if self._closed:
            return
        await self._queue.put({"type": "interrupted", "simulated": True})

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        while True:
            item = await self._queue.get()
            if item is None:
                break
            yield item

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            await self._queue.put(None)


class OfflineMockVoiceProvider:
    """Offline voice provider used when ``offline_mode=True``."""

    async def open_session(self, *, session_id: str) -> OfflineMockVoiceSession:
        return OfflineMockVoiceSession(session_id=session_id)


class DisabledVertexLiveProvider:
    """Placeholder Vertex AI Live adapter that refuses live connections in M1."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def open_session(self, *, session_id: str) -> VoiceProviderSession:
        if self._settings.offline_mode or not self._settings.enable_live_gemini:
            raise ConfigurationError(
                "Live Gemini / Vertex AI connections are disabled in Milestone M1."
            )
        if self._settings.gcp_project_id != AUTHORIZED_GCP_PROJECT_ID:
            raise ConfigurationError("Unauthorized GCP project for Vertex Live.")
        raise NotImplementedError("Vertex Live connection is deferred to M2+.")
