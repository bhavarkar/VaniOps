"""Tests for M2 Gemini Live provider, mocked SDK session, and configuration rules."""

from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

import pytest

from app.audit import AuditLogger
from app.auth import AuthPrincipal
from app.config import (
    DEFAULT_GEMINI_LIVE_MODEL,
    SUPPORTED_GEMINI_FALLBACK_MODEL,
    ConfigurationError,
    Settings,
    load_settings,
)
from app.repository import InMemoryEnterpriseRepository
from app.tools import EnterpriseToolRegistry
from app.voice_provider import VertexGeminiLiveProvider


def _make_live_settings(**overrides) -> Settings:
    params = {
        "offline_mode": False,
        "deployment_mode": "local",
        "bind_host": "127.0.0.1",
        "voice_provider_mode": "gemini_live",
        "allow_live_model_calls": True,
        "enable_live_gemini": True,
        "repository_mode": "synthetic_in_memory",
        "allow_dev_auth": True,
        "auth_secret": "test-live-config-secret",
    }
    params.update(overrides)
    return Settings(**params)


def test_live_provider_disabled_by_default() -> None:
    settings = load_settings({})
    assert settings.offline_mode is True
    assert settings.voice_provider_mode == "offline_mock"
    assert settings.allow_live_model_calls is False
    assert settings.gemini_live_model == DEFAULT_GEMINI_LIVE_MODEL


def test_live_provider_requires_explicit_enablement() -> None:
    with pytest.raises(ConfigurationError, match="allow_live_model_calls=True"):
        Settings(
            offline_mode=False,
            voice_provider_mode="gemini_live",
            allow_live_model_calls=False,
        )


def test_local_live_testing_requires_loopback_bind_host() -> None:
    with pytest.raises(ConfigurationError, match="loopback"):
        _make_live_settings(bind_host="0.0.0.0")


def test_live_settings_enforce_conservative_cost_limits_and_no_firestore() -> None:
    settings = _make_live_settings()
    assert settings.effective_max_concurrent_sessions == 1
    assert settings.effective_max_session_duration_seconds == 60
    assert settings.max_provider_retries == 0
    assert settings.repository_mode == "synthetic_in_memory"

    with pytest.raises(ConfigurationError, match="Firestore"):
        _make_live_settings(repository_mode="firestore")


def test_fallback_model_supported_without_silent_switching() -> None:
    s_fallback = _make_live_settings(gemini_live_model=SUPPORTED_GEMINI_FALLBACK_MODEL)
    assert s_fallback.gemini_live_model == SUPPORTED_GEMINI_FALLBACK_MODEL

    with pytest.raises(ConfigurationError, match="Unsupported Gemini Live model"):
        _make_live_settings(gemini_live_model="unverified-future-model")


class _FakeAsyncSdkSession:
    def __init__(self, incoming_messages: list[object]) -> None:
        self._incoming = incoming_messages
        self.realtime_inputs: list[dict] = []
        self.tool_responses: list[list] = []
        self.closed = False

    async def send_realtime_input(self, **kwargs) -> None:
        self.realtime_inputs.append(kwargs)

    async def send_tool_response(self, *, function_responses) -> None:
        self.tool_responses.append(list(function_responses))

    async def receive(self):
        for msg in self._incoming:
            await asyncio.sleep(0)
            yield msg
        while not self.closed:
            await asyncio.sleep(0.05)


class _FakeConnectCM:
    def __init__(self, sdk_session: _FakeAsyncSdkSession) -> None:
        self._session = sdk_session
        self.exited = False

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, exc_type, exc, tb):
        self.exited = True
        self._session.closed = True


def _build_mocked_provider(incoming_messages: list[object]):
    settings = _make_live_settings()
    repo = InMemoryEnterpriseRepository()
    audit = AuditLogger()
    registry = EnterpriseToolRegistry(repo, settings, audit)
    sdk_session = _FakeAsyncSdkSession(incoming_messages)
    connect_cm = _FakeConnectCM(sdk_session)
    captured_client_kwargs: dict = {}

    class _FakeClient:
        class _Aio:
            class _Live:
                @staticmethod
                def connect(*, model, config):
                    captured_client_kwargs["model"] = model
                    captured_client_kwargs["config"] = config
                    return connect_cm

            live = _Live()

        aio = _Aio()

    def _client_factory(**kwargs):
        captured_client_kwargs.update(kwargs)
        return _FakeClient()

    provider = VertexGeminiLiveProvider(
        settings,
        registry,
        audit,
        client_factory=_client_factory,
        credentials_loader=lambda: (SimpleNamespace(quota_project_id="vaniops-hackathon"), "vaniops-hackathon"),
    )
    return provider, sdk_session, connect_cm, audit, captured_client_kwargs


def test_mocked_gemini_session_full_lifecycle() -> None:
    async def _run() -> None:
        pcm_in = b"\x01\x02" * 640  # 1,280 bytes (40 ms @ 16 kHz)
        pcm_out = b"\x03\x04" * 480

        messages = [
            SimpleNamespace(setup_complete=SimpleNamespace()),
            SimpleNamespace(
                server_content=SimpleNamespace(
                    input_transcription=SimpleNamespace(text="CNC-04 E-402 check karo"),
                    output_transcription=SimpleNamespace(text="Checking synthetic manual."),
                    model_turn=SimpleNamespace(
                        parts=[
                            SimpleNamespace(
                                inline_data=SimpleNamespace(mime_type="audio/pcm;rate=24000", data=pcm_out),
                                text=None,
                            )
                        ]
                    ),
                    interrupted=False,
                )
            ),
            SimpleNamespace(
                tool_call=SimpleNamespace(
                    function_calls=[
                        SimpleNamespace(id="call-101", name="search_enterprise_knowledge", args={"query": "E-402"})
                    ]
                )
            ),
            SimpleNamespace(
                tool_call_cancellation=SimpleNamespace(ids=["call-202"]),
            ),
            SimpleNamespace(
                tool_call=SimpleNamespace(
                    function_calls=[
                        SimpleNamespace(id="call-202", name="check_spare_inventory", args={"sku_or_part": "SV-88"})
                    ]
                )
            ),
            SimpleNamespace(
                usage_metadata=SimpleNamespace(
                    prompt_token_count=120,
                    response_token_count=45,
                    total_token_count=165,
                )
            ),
        ]

        provider, sdk_session, connect_cm, audit, client_kwargs = _build_mocked_provider(messages)
        principal = AuthPrincipal(subject="op-live-1", role="operator", issued_at=100, expires_at=200)
        session = await provider.open_session(session_id="sess-live-1", principal=principal)

        assert client_kwargs["vertexai"] is True
        assert client_kwargs["project"] == "vaniops-hackathon"
        assert client_kwargs["location"] == "us-central1"
        assert client_kwargs["model"] == DEFAULT_GEMINI_LIVE_MODEL

        await session.send_audio(pcm_in)
        await session.send_text("Hello")
        await session.end_turn()

        assert sdk_session.realtime_inputs[0]["audio"].mime_type == "audio/pcm;rate=16000"
        assert sdk_session.realtime_inputs[0]["audio"].data == pcm_in
        assert sdk_session.realtime_inputs[1]["text"] == "Hello"
        assert sdk_session.realtime_inputs[2]["audio_stream_end"] is True

        observed: list[dict] = []
        async for ev in session.events():
            observed.append(ev)
            if ev["type"] == "usage":
                break

        await session.close()
        assert connect_cm.exited is True

        types_seen = [e["type"] for e in observed]
        assert "setup_complete" in types_seen
        assert "transcript" in types_seen
        assert "audio_out" in types_seen
        assert "tool_event" in types_seen
        assert "tool_cancelled" in types_seen
        assert "usage" in types_seen

        audio_ev = next(e for e in observed if e["type"] == "audio_out")
        assert base64.b64decode(audio_ev["data"]) == pcm_out
        assert audio_ev["sample_rate"] == 24000
        assert audio_ev["simulated"] is False

        # Only call-101 should have produced a tool response; call-202 was canceled.
        assert len(sdk_session.tool_responses) == 1
        assert sdk_session.tool_responses[0][0].id == "call-101"
        assert sdk_session.tool_responses[0][0].name == "search_enterprise_knowledge"

        usage_ev = next(e for e in observed if e["type"] == "usage")
        assert usage_ev["total_token_count"] == 165
        assert any(e.event_type == "live_usage_metadata" for e in audit.events)

    asyncio.run(_run())


def test_interruption_clears_queued_audio_events() -> None:
    async def _run() -> None:
        pcm_out = b"\x05\x06" * 320
        messages = [
            SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(
                        parts=[
                            SimpleNamespace(
                                inline_data=SimpleNamespace(mime_type="audio/pcm;rate=24000", data=pcm_out),
                                text=None,
                            ),
                            SimpleNamespace(
                                inline_data=SimpleNamespace(mime_type="audio/pcm;rate=24000", data=pcm_out),
                                text=None,
                            ),
                        ]
                    ),
                    interrupted=False,
                )
            ),
            SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=None,
                    interrupted=True,
                )
            ),
        ]
        provider, _, _, _, _ = _build_mocked_provider(messages)
        session = await provider.open_session(session_id="sess-int-1")
        # Allow receiver loop to process both messages before reading queue
        await asyncio.sleep(0.05)

        events: list[dict] = []
        while not session._queue.empty():
            item = session._queue.get_nowait()
            if item is not None:
                events.append(item)

        await session.close()
        assert events == [{"type": "interrupted", "simulated": False}]

    asyncio.run(_run())


def test_multi_turn_receive_continues_after_turn_complete() -> None:
    async def _run() -> None:
        turn1 = [
            SimpleNamespace(
                server_content=SimpleNamespace(
                    output_transcription=SimpleNamespace(text="Turn 1 reply"),
                    turn_complete=True,
                )
            )
        ]
        turn2 = [
            SimpleNamespace(
                server_content=SimpleNamespace(
                    output_transcription=SimpleNamespace(text="Turn 2 reply"),
                    turn_complete=True,
                )
            )
        ]

        class _MultiTurnSdkSession:
            def __init__(self) -> None:
                self._turns = [turn1, turn2]
                self.closed = False

            async def send_realtime_input(self, **kwargs) -> None:
                _ = kwargs

            async def receive(self):
                if self._turns:
                    for msg in self._turns.pop(0):
                        await asyncio.sleep(0)
                        yield msg
                else:
                    while not self.closed:
                        await asyncio.sleep(0.05)

        settings = _make_live_settings()
        repo = InMemoryEnterpriseRepository()
        audit = AuditLogger()
        registry = EnterpriseToolRegistry(repo, settings, audit)
        sdk_session = _MultiTurnSdkSession()
        cm = _FakeConnectCM(sdk_session)

        class _FakeClient:
            class _Aio:
                class _Live:
                    @staticmethod
                    def connect(*, model, config):
                        _ = (model, config)
                        return cm

                live = _Live()

            aio = _Aio()

        provider = VertexGeminiLiveProvider(
            settings,
            registry,
            audit,
            client_factory=lambda **_: _FakeClient(),
            credentials_loader=lambda: (SimpleNamespace(quota_project_id="vaniops-hackathon"), "vaniops-hackathon"),
        )
        session = await provider.open_session(session_id="sess-multi")
        observed: list[dict] = []
        async for ev in session.events():
            observed.append(ev)
            if ev.get("text") == "Turn 2 reply":
                break
        await session.close()
        texts = [e.get("text") for e in observed if e.get("type") == "transcript"]
        assert texts == ["Turn 1 reply", "Turn 2 reply"]

    asyncio.run(_run())


def test_isolated_adc_path_and_missing_file_rejection(tmp_path) -> None:
    from app.config import load_isolated_adc_credentials, resolve_isolated_adc_path

    path = resolve_isolated_adc_path({"LOCALAPPDATA": str(tmp_path)})
    assert path.endswith(r"VaniOps\gcloud\application_default_credentials.json") or path.endswith(
        "VaniOps/gcloud/application_default_credentials.json"
    )
    with pytest.raises(ConfigurationError, match="Isolated VaniOps ADC file not found"):
        load_isolated_adc_credentials(adc_path=path)


def test_manual_live_smoke_refuses_without_explicit_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.manual_live_smoke as smoke

    monkeypatch.delenv("VANIOPS_ALLOW_LIVE_MODEL_CALLS", raising=False)
    assert smoke.main([]) == 2

    monkeypatch.setenv("VANIOPS_ALLOW_LIVE_MODEL_CALLS", "false")
    assert smoke.main(["--authorize-live-test"]) == 2

    monkeypatch.setenv("VANIOPS_ALLOW_LIVE_MODEL_CALLS", "true")
    monkeypatch.setenv("VANIOPS_VOICE_PROVIDER", "offline_mock")
    assert smoke.main(["--authorize-live-test"]) == 2

