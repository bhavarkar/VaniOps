"""Voice provider abstraction and Gemini Live SDK adapter (Milestone M2).

Offline mode uses ``OfflineMockVoiceProvider``. Live Gemini connections require
explicit ``voice_provider_mode='gemini_live'`` and ``allow_live_model_calls=True``
and use the official ``google-genai`` SDK configured for Vertex AI in
``vaniops-hackathon`` / ``us-central1``.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, Protocol

from app.audit import AuditLogger
from app.auth import AuthPrincipal
from app.config import (
    AUTHORIZED_GCP_PROJECT_ID,
    ConfigurationError,
    Settings,
    load_isolated_adc_credentials,
    validate_credential_quota_project,
)
from app.prompts import VANIOPS_SYSTEM_INSTRUCTION
from app.tools import (
    GEMINI_ACTIVE_TOOL_DECLARATIONS,
    GEMINI_WRITE_TOOL_DECLARATIONS,
    EnterpriseToolRegistry,
)


@dataclass(frozen=True)
class GeminiModelProfile:
    """Compatibility profile for a Gemini Live model family."""

    model_id: str
    api_version: str
    supports_proactivity: bool = False


def get_model_profile(model_id: str) -> GeminiModelProfile:
    """Return explicit compatibility profile without silent model switching."""
    if model_id == "gemini-3.8-live":
        return GeminiModelProfile(
            model_id=model_id,
            api_version="v1beta1",
            supports_proactivity=True,
        )
    return GeminiModelProfile(
        model_id=model_id,
        api_version="v1beta1",
        supports_proactivity=False,
    )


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

    async def open_session(
        self,
        *,
        session_id: str,
        principal: AuthPrincipal | None = None,
    ) -> VoiceProviderSession:
        ...


def _clear_queue(queue: asyncio.Queue[dict[str, Any] | None]) -> int:
    """Drain queued events (e.g., stale outbound audio) without closing."""
    dropped = 0
    while True:
        try:
            item = queue.get_nowait()
        except asyncio.QueueEmpty:
            break
        if item is None:
            # Preserve sentinel if already closing.
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(None)
            break
        dropped += 1
    return dropped


def _enqueue_bounded(
    queue: asyncio.Queue[dict[str, Any] | None],
    item: dict[str, Any] | None,
) -> None:
    """Enqueue event with backpressure: drop oldest non-sentinel item if full."""
    if queue.full():
        try:
            oldest = queue.get_nowait()
            if oldest is None:
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait(None)
        except asyncio.QueueEmpty:
            pass
    with contextlib.suppress(asyncio.QueueFull):
        queue.put_nowait(item)


class OfflineMockVoiceSession:
    """In-memory deterministic voice session for offline tests and local dev."""

    def __init__(self, session_id: str, *, max_queue: int = 32) -> None:
        self.session_id = session_id
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=max_queue)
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
        _enqueue_bounded(
            self._queue,
            {
                "type": "transcript",
                "role": "agent",
                "text": f"[offline-mock] Received: {text}",
                "synthetic": True,
                "simulated": True,
            },
        )
        silence_pcm = base64.b64encode(b"\x00" * 64).decode("ascii")
        _enqueue_bounded(
            self._queue,
            {
                "type": "audio_out",
                "data": silence_pcm,
                "sample_rate": 24000,
                "synthetic": True,
                "simulated": True,
            },
        )

    async def end_turn(self) -> None:
        if self._closed:
            return
        _enqueue_bounded(
            self._queue,
            {
                "type": "transcript",
                "role": "agent",
                "text": "[offline-mock] Turn acknowledged.",
                "synthetic": True,
                "simulated": True,
            },
        )

    async def cancel(self) -> None:
        if self._closed:
            return
        _clear_queue(self._queue)
        _enqueue_bounded(self._queue, {"type": "interrupted", "simulated": True})

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        while True:
            item = await self._queue.get()
            if item is None:
                break
            yield item

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            _clear_queue(self._queue)
            _enqueue_bounded(self._queue, None)


class OfflineMockVoiceProvider:
    """Offline voice provider used when ``voice_provider_mode='offline_mock'``."""

    async def open_session(
        self,
        *,
        session_id: str,
        principal: AuthPrincipal | None = None,
    ) -> OfflineMockVoiceSession:
        _ = principal
        return OfflineMockVoiceSession(session_id=session_id)


def build_live_connect_config(settings: Settings) -> Any:
    """Build ``google.genai.types.LiveConnectConfig`` for Vertex Gemini Live."""
    from google.genai import types

    _ = get_model_profile(settings.gemini_live_model)
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Aoede")
            )
        ),
        system_instruction=types.Content(
            parts=[types.Part(text=VANIOPS_SYSTEM_INSTRUCTION)]
        ),
        tools=[
            types.Tool(
                function_declarations=(
                    [*GEMINI_ACTIVE_TOOL_DECLARATIONS, *GEMINI_WRITE_TOOL_DECLARATIONS]
                    if settings.enable_write_tools
                    else GEMINI_ACTIVE_TOOL_DECLARATIONS
                )
            )
        ],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )


class VertexGeminiLiveSession:
    """Bridges a WebSocket voice session to a ``google-genai`` ``AsyncSession``."""

    def __init__(
        self,
        *,
        session_id: str,
        sdk_cm: Any,
        sdk_session: Any,
        sdk_client: Any,
        settings: Settings,
        tool_registry: EnterpriseToolRegistry,
        audit_logger: AuditLogger,
        principal: AuthPrincipal | None = None,
    ) -> None:
        self.session_id = session_id
        self._sdk_cm = sdk_cm
        self._sdk_session = sdk_session
        self._sdk_client = sdk_client
        self._settings = settings
        self._tools = tool_registry
        self._audit = audit_logger
        self._principal = principal
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(
            maxsize=settings.max_outbound_audio_queue
        )
        self._closed = False
        self._cancelled_call_ids: set[str] = set()
        self._last_turn_ts: float | None = None
        self._first_audio_sent = False
        self._receiver_task = asyncio.create_task(self._receive_loop())

    async def send_audio(self, pcm_bytes: bytes) -> None:
        if self._closed:
            return
        from google.genai import types

        self._first_audio_sent = False
        await self._sdk_session.send_realtime_input(
            audio=types.Blob(
                data=pcm_bytes,
                mime_type=f"audio/pcm;rate={self._settings.input_audio_sample_rate_hz}",
            )
        )

    async def send_text(self, text: str) -> None:
        if self._closed:
            return
        self._last_turn_ts = time.perf_counter()
        self._first_audio_sent = False
        await self._sdk_session.send_realtime_input(text=text)

    async def end_turn(self) -> None:
        if self._closed:
            return
        self._last_turn_ts = time.perf_counter()
        self._first_audio_sent = False
        await self._sdk_session.send_realtime_input(audio_stream_end=True)

    async def cancel(self) -> None:
        if self._closed:
            return
        _clear_queue(self._queue)
        _enqueue_bounded(self._queue, {"type": "interrupted", "simulated": False})

    async def _receive_loop(self) -> None:
        try:
            while not self._closed:
                received_any = False
                async for msg in self._sdk_session.receive():
                    received_any = True
                    if self._closed:
                        break
                    await self._handle_server_message(msg)
                if not received_any:
                    break
        except asyncio.CancelledError:
            pass
        except Exception:
            self._audit.emit(
                "live_provider_error",
                actor_id=self._principal.subject if self._principal else None,
                actor_role=self._principal.role if self._principal else None,
                session_id=self.session_id,
            )
            _enqueue_bounded(
                self._queue,
                {
                    "type": "error",
                    "code": "VOICE_PROVIDER_ERROR",
                    "message": "Live voice provider session encountered an error.",
                },
            )
        finally:
            _enqueue_bounded(self._queue, None)

    async def _handle_server_message(self, msg: Any) -> None:
        from google.genai import types

        if getattr(msg, "setup_complete", None) is not None:
            _enqueue_bounded(
                self._queue,
                {
                    "type": "setup_complete",
                    "model": self._settings.gemini_live_model,
                    "simulated": False,
                },
            )

        tool_call_cancel = getattr(msg, "tool_call_cancellation", None)
        if tool_call_cancel and getattr(tool_call_cancel, "ids", None):
            cancelled_ids = [str(cid) for cid in tool_call_cancel.ids]
            self._cancelled_call_ids.update(cancelled_ids)
            _enqueue_bounded(
                self._queue,
                {
                    "type": "tool_cancelled",
                    "ids": cancelled_ids,
                    "simulated": False,
                },
            )

        tool_call = getattr(msg, "tool_call", None)
        if tool_call and getattr(tool_call, "function_calls", None):
            responses: list[types.FunctionResponse] = []
            for fc in tool_call.function_calls:
                call_id = getattr(fc, "id", None)
                fn_name = getattr(fc, "name", "")
                fn_args = getattr(fc, "args", None) or {}
                if call_id and str(call_id) in self._cancelled_call_ids:
                    continue
                result = await self._tools.execute(
                    fn_name,
                    fn_args,
                    principal=self._principal,
                    session_id=self.session_id,
                )
                if call_id and str(call_id) in self._cancelled_call_ids:
                    continue
                _enqueue_bounded(
                    self._queue,
                    {
                        "type": "tool_event",
                        "id": call_id,
                        "tool": fn_name,
                        "result": result,
                        "simulated": False,
                    },
                )
                responses.append(
                    types.FunctionResponse(
                        id=call_id,
                        name=fn_name,
                        response={"result": result},
                    )
                )
            if responses and not self._closed:
                await self._sdk_session.send_tool_response(
                    function_responses=responses
                )

        server_content = getattr(msg, "server_content", None)
        if server_content is not None:
            if getattr(server_content, "interrupted", False):
                _clear_queue(self._queue)
                self._first_audio_sent = False
                _enqueue_bounded(
                    self._queue,
                    {"type": "interrupted", "simulated": False},
                )

            in_tr = getattr(server_content, "input_transcription", None)
            if in_tr and getattr(in_tr, "text", None):
                _enqueue_bounded(
                    self._queue,
                    {
                        "type": "transcript",
                        "role": "user",
                        "text": in_tr.text,
                        "simulated": False,
                    },
                )

            out_tr = getattr(server_content, "output_transcription", None)
            if out_tr and getattr(out_tr, "text", None):
                _enqueue_bounded(
                    self._queue,
                    {
                        "type": "transcript",
                        "role": "agent",
                        "text": out_tr.text,
                        "simulated": False,
                    },
                )

            model_turn = getattr(server_content, "model_turn", None)
            if model_turn and getattr(model_turn, "parts", None):
                for part in model_turn.parts:
                    inline = getattr(part, "inline_data", None)
                    if inline and str(getattr(inline, "mime_type", "")).startswith("audio/pcm"):
                        if not self._first_audio_sent and self._last_turn_ts is not None:
                            ttfa_ms = round((time.perf_counter() - self._last_turn_ts) * 1000)
                            _enqueue_bounded(
                                self._queue,
                                {"type": "latency", "ttfa_ms": ttfa_ms},
                            )
                            self._first_audio_sent = True
                        raw_data = getattr(inline, "data", b"")
                        b64_audio = (
                            raw_data
                            if isinstance(raw_data, str)
                            else base64.b64encode(raw_data).decode("ascii")
                        )
                        _enqueue_bounded(
                            self._queue,
                            {
                                "type": "audio_out",
                                "data": b64_audio,
                                "sample_rate": self._settings.output_audio_sample_rate_hz,
                                "simulated": False,
                            },
                        )
                    text_part = getattr(part, "text", None)
                    if text_part:
                        _enqueue_bounded(
                            self._queue,
                            {
                                "type": "transcript",
                                "role": "agent",
                                "text": text_part,
                                "simulated": False,
                            },
                        )

            if getattr(server_content, "turn_complete", False):
                _enqueue_bounded(
                    self._queue,
                    {"type": "turn_complete", "simulated": False},
                )

        usage = getattr(msg, "usage_metadata", None)
        if usage is not None:
            usage_payload = {
                "prompt_token_count": getattr(usage, "prompt_token_count", None),
                "response_token_count": getattr(usage, "response_token_count", None),
                "total_token_count": getattr(usage, "total_token_count", None),
            }
            self._audit.emit(
                "live_usage_metadata",
                actor_id=self._principal.subject if self._principal else None,
                actor_role=self._principal.role if self._principal else None,
                session_id=self.session_id,
                details=usage_payload,
            )
            _enqueue_bounded(
                self._queue,
                {"type": "usage", **usage_payload},
            )

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        while True:
            item = await self._queue.get()
            if item is None:
                break
            yield item

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if not self._receiver_task.done():
            self._receiver_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._receiver_task
        with contextlib.suppress(Exception):
            await self._sdk_cm.__aexit__(None, None, None)
        if self._sdk_client is not None and hasattr(self._sdk_client, "close"):
            with contextlib.suppress(Exception):
                self._sdk_client.close()
        _clear_queue(self._queue)
        _enqueue_bounded(self._queue, None)


class VertexGeminiLiveProvider:
    """Vertex AI Gemini Live provider using ``google-genai`` SDK."""

    def __init__(
        self,
        settings: Settings,
        tool_registry: EnterpriseToolRegistry,
        audit_logger: AuditLogger,
        *,
        client_factory: Callable[..., Any] | None = None,
        credentials_loader: Callable[[], tuple[Any, str | None]] | None = None,
    ) -> None:
        self._settings = settings
        self._tools = tool_registry
        self._audit = audit_logger
        self._client_factory = client_factory
        self._credentials_loader = credentials_loader

    def _create_client(self) -> Any:
        if self._settings.offline_mode or not self._settings.allow_live_model_calls:
            raise ConfigurationError(
                "Live Gemini / Vertex AI connections are disabled."
            )
        if self._settings.gcp_project_id != AUTHORIZED_GCP_PROJECT_ID:
            raise ConfigurationError("Unauthorized GCP project for Vertex Live.")

        if self._credentials_loader is not None:
            creds, _ = self._credentials_loader()
            validate_credential_quota_project(
                creds,
                allow_cloud_service_account=(self._settings.deployment_mode == "cloud"),
            )
        elif self._settings.deployment_mode == "cloud":
            import google.auth

            creds, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            validate_credential_quota_project(creds, allow_cloud_service_account=True)
        else:
            creds, _ = load_isolated_adc_credentials()

        profile = get_model_profile(self._settings.gemini_live_model)
        if self._client_factory is not None:
            return self._client_factory(
                vertexai=True,
                project=self._settings.gcp_project_id,
                location=self._settings.gcp_location,
                credentials=creds,
                api_version=profile.api_version,
            )

        from google import genai
        from google.genai import types

        return genai.Client(
            vertexai=True,
            project=self._settings.gcp_project_id,
            location=self._settings.gcp_location,
            credentials=creds,
            http_options=types.HttpOptions(api_version=profile.api_version),
        )

    async def open_session(
        self,
        *,
        session_id: str,
        principal: AuthPrincipal | None = None,
    ) -> VertexGeminiLiveSession:
        client = self._create_client()
        config = build_live_connect_config(self._settings)
        sdk_cm = client.aio.live.connect(
            model=self._settings.gemini_live_model,
            config=config,
        )
        try:
            sdk_session = await asyncio.wait_for(sdk_cm.__aenter__(), timeout=15.0)
        except Exception:
            if hasattr(client, "close"):
                with contextlib.suppress(Exception):
                    client.close()
            raise
        return VertexGeminiLiveSession(
            session_id=session_id,
            sdk_cm=sdk_cm,
            sdk_session=sdk_session,
            sdk_client=client,
            settings=self._settings,
            tool_registry=self._tools,
            audit_logger=self._audit,
            principal=principal,
        )


# Preserve M1 import name for backwards compatibility in tests/imports.
DisabledVertexLiveProvider = VertexGeminiLiveProvider
