"""Tests for M1.3/M1.6 WebSocket auth, origin, validation, limits, and cleanup."""

from __future__ import annotations

import base64
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.audit import AuditLogger
from app.auth import AuthService
from app.config import Settings
from app.factory import create_app


def test_unauthorized_websocket_rejected(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/live", headers={"Origin": "http://localhost:3000"}):
            pass

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/live",
            headers={
                "Origin": "http://localhost:3000",
                "Authorization": "Bearer bad.token.value",
            },
        ):
            pass


def test_websocket_credentials_in_url_rejected(
    client: TestClient,
    operator_token: str,
) -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            f"/ws/live?token={operator_token}",
            headers={"Origin": "http://localhost:3000"},
        ):
            pass


def test_invalid_websocket_origin_rejected(
    client: TestClient,
    operator_token: str,
) -> None:
    # Missing Origin header
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/live",
            headers={"Authorization": f"Bearer {operator_token}"},
        ):
            pass

    # Disallowed Origin header
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/live",
            headers={
                "Origin": "https://evil.example",
                "Authorization": f"Bearer {operator_token}",
            },
        ):
            pass


def test_expired_websocket_auth_rejected(offline_settings: Settings) -> None:
    now = [2000.0]
    auth = AuthService(offline_settings, clock=lambda: now[0])
    app = create_app(settings=offline_settings, auth_service=auth)
    client = TestClient(app)

    token = auth.issue_dev_token("op-ws-exp", role="operator", ttl_seconds=30)
    now[0] = 2031.0

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/live",
            headers={
                "Origin": "http://localhost:3000",
                "Authorization": f"Bearer {token}",
            },
        ):
            pass


def test_invalid_audio_and_oversized_messages_rejected(
    client: TestClient,
    operator_token: str,
) -> None:
    headers = {
        "Origin": "http://localhost:3000",
        "Authorization": f"Bearer {operator_token}",
    }
    with client.websocket_connect("/ws/live", headers=headers) as ws:
        # Invalid base64 audio
        ws.send_text(json.dumps({"type": "pcm_audio", "data": "not-valid-base64!!!"}))
        err1 = ws.receive_json()
        assert err1["type"] == "error"
        assert err1["code"] == "INVALID_MESSAGE"

        # Decoded audio > 16 KiB
        oversized_audio = base64.b64encode(b"\x01" * (16 * 1024 + 1)).decode("ascii")
        ws.send_text(json.dumps({"type": "pcm_audio", "data": oversized_audio}))
        err2 = ws.receive_json()
        assert err2["type"] == "error"
        assert err2["code"] == "INVALID_MESSAGE"

        # Oversized WebSocket message (> 64 KiB)
        huge_payload = json.dumps({"type": "text_prompt", "text": "x" * (65 * 1024)})
        ws.send_text(huge_payload)
        err3 = ws.receive_json()
        assert err3["type"] == "error"
        assert err3["code"] == "INVALID_MESSAGE"

        # Valid text prompt still works via offline mock provider
        ws.send_text(json.dumps({"type": "text_prompt", "text": "Check fault E-402"}))
        tr = ws.receive_json()
        assert tr["type"] == "transcript"
        assert tr["simulated"] is True
        audio = ws.receive_json()
        assert audio["type"] == "audio_out"
        assert audio["simulated"] is True

        # Malformed JSON is rejected cleanly without disconnecting
        ws.send_text("{not-valid-json")
        err4 = ws.receive_json()
        assert err4["type"] == "error"
        assert err4["code"] == "INVALID_MESSAGE"

        # Cancel message triggers simulated interrupted event
        ws.send_text(json.dumps({"type": "cancel"}))
        interrupted = ws.receive_json()
        assert interrupted["type"] == "interrupted"
        assert interrupted["simulated"] is True


def test_session_limits_enforced_and_resources_released(
    test_app,
    client: TestClient,
) -> None:
    auth: AuthService = test_app.state.auth_service
    op1_token = auth.issue_dev_token("op-1", role="operator")
    op2_token = auth.issue_dev_token("op-2", role="operator")
    sup_token = auth.issue_dev_token("sup-1", role="supervisor")

    h_op1 = {"Origin": "http://localhost:3000", "Authorization": f"Bearer {op1_token}"}
    h_op2 = {"Origin": "http://localhost:3000", "Authorization": f"Bearer {op2_token}"}
    h_sup = {"Origin": "http://localhost:3000", "Authorization": f"Bearer {sup_token}"}

    with client.websocket_connect("/ws/live", headers=h_op1):
        assert test_app.state.session_manager.active_count == 1

        # Same operator cannot open a second concurrent session (limit = 1)
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/live", headers=h_op1):
                pass

        # Different operator can open session #2 (global limit = 2)
        with client.websocket_connect("/ws/live", headers=h_op2):
            assert test_app.state.session_manager.active_count == 2

            # Third concurrent session is rejected (global limit = 2)
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/ws/live", headers=h_sup):
                    pass

    # After disconnect, session slots are released
    assert test_app.state.session_manager.active_count == 0
    with client.websocket_connect("/ws/live", headers=h_op1):
        assert test_app.state.session_manager.active_count == 1
    assert test_app.state.session_manager.active_count == 0


def test_session_duration_timeout_enforced() -> None:
    short_settings = Settings(
        offline_mode=True,
        allow_dev_auth=True,
        auth_secret="test-secret-timeout",
        max_session_duration_seconds=1,
        allowed_origins=("http://localhost:3000",),
    )
    audit = AuditLogger()
    app = create_app(settings=short_settings, audit_logger=audit)
    client = TestClient(app)
    token = app.state.auth_service.issue_dev_token("op-timeout", role="operator")

    with client.websocket_connect(
        "/ws/live",
        headers={"Origin": "http://localhost:3000", "Authorization": f"Bearer {token}"},
    ) as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert msg["code"] == "SESSION_TIMEOUT"

    assert app.state.session_manager.active_count == 0
    ended_events = [e for e in audit.events if e.event_type == "ws_session_ended"]
    assert len(ended_events) == 1
    assert ended_events[0].details["reason"] == "session_timeout"
