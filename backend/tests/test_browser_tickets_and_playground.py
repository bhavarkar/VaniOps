"""Tests for M2 browser WebSocket connection tickets and minimal playground."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.auth import ConnectionTicketStore
from app.config import Settings
from app.factory import create_app


def test_browser_ticket_single_use_and_replay_prevented(
    client: TestClient,
    operator_token: str,
) -> None:
    ticket_resp = client.post(
        "/ws/ticket",
        headers={
            "Origin": "http://localhost:3000",
            "Authorization": f"Bearer {operator_token}",
        },
    )
    assert ticket_resp.status_code == 200
    body = ticket_resp.json()
    ticket = body["ticket"]
    assert body["subprotocol"] == "vaniops.v1"

    # First connection with valid ticket and matching origin succeeds & negotiates subprotocol.
    with client.websocket_connect(
        "/ws/live",
        headers={
            "Origin": "http://localhost:3000",
            "Sec-WebSocket-Protocol": f"vaniops.v1, vaniops-ticket.{ticket}",
        },
    ) as ws:
        assert ws.accepted_subprotocol == "vaniops.v1"
        ws.send_json({"type": "text_prompt", "text": "ticket test"})
        tr = ws.receive_json()
        assert tr["type"] == "transcript"
        assert tr["simulated"] is True

    # Replaying the same single-use ticket must be rejected.
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/live",
            headers={
                "Origin": "http://localhost:3000",
                "Sec-WebSocket-Protocol": f"vaniops.v1, vaniops-ticket.{ticket}",
            },
        ):
            pass


def test_browser_ticket_origin_mismatch_and_url_ticket_rejected(
    client: TestClient,
    operator_token: str,
) -> None:
    ticket_resp = client.post(
        "/ws/ticket",
        headers={
            "Origin": "http://localhost:3000",
            "Authorization": f"Bearer {operator_token}",
        },
    )
    ticket = ticket_resp.json()["ticket"]

    # Putting ticket in URL query string is forbidden.
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            f"/ws/live?ticket={ticket}",
            headers={"Origin": "http://localhost:3000"},
        ):
            pass

    # Using ticket from a different allowed origin is rejected.
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/live",
            headers={
                "Origin": "http://127.0.0.1:3000",
                "Sec-WebSocket-Protocol": f"vaniops.v1, vaniops-ticket.{ticket}",
            },
        ):
            pass


def test_expired_browser_ticket_rejected(offline_settings: Settings) -> None:
    now = [500.0]
    store = ConnectionTicketStore(ttl_seconds=30, max_tickets=10, clock=lambda: now[0])
    app = create_app(settings=offline_settings, ticket_store=store)
    client = TestClient(app)
    token = app.state.auth_service.issue_dev_token("op-t", role="operator")

    ticket_resp = client.post(
        "/ws/ticket",
        headers={
            "Origin": "http://localhost:3000",
            "Authorization": f"Bearer {token}",
        },
    )
    ticket = ticket_resp.json()["ticket"]
    now[0] = 531.0

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/live",
            headers={
                "Origin": "http://localhost:3000",
                "Sec-WebSocket-Protocol": f"vaniops.v1, vaniops-ticket.{ticket}",
            },
        ):
            pass


def test_playground_static_assets_served_without_credentials(client: TestClient) -> None:
    idx = client.get("/")
    assert idx.status_code == 200
    assert "VaniOps M2 Voice Playground" in idx.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "vaniops-ticket." in js.text

    worklet = client.get("/static/pcm-processor.js")
    assert worklet.status_code == 200
    assert "pcm16-capture-processor" in worklet.text


def test_audio_worklet_resampling_44100_to_16000_deterministic() -> None:
    import shutil
    import subprocess
    from pathlib import Path

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available")

    processor_path = Path(__file__).resolve().parent.parent / "static" / "pcm-processor.js"
    js_harness = f"""
    const fs = require('fs');
    global.sampleRate = 44100;
    let RegisteredClass = null;
    global.AudioWorkletProcessor = class {{ constructor() {{ this.port = {{ postMessage: (buf) => chunks.push(buf) }}; }} }};
    global.registerProcessor = (_name, cls) => {{ RegisteredClass = cls; }};
    const chunks = [];
    eval(fs.readFileSync({str(processor_path)!r}, 'utf8'));
    const proc = new RegisteredClass();
    // Feed 20 frames of 128 samples at 44.1kHz (~58ms -> ~928 samples at 16kHz -> 1 full 640-sample chunk)
    const frame = new Float32Array(128).fill(0.5);
    for (let i = 0; i < 20; i++) proc.process([[frame]]);
    if (chunks.length !== 1) throw new Error('Expected 1 chunk, got ' + chunks.length);
    if (chunks[0].pcmBuffer.byteLength !== 1280) throw new Error('Expected 1280 bytes, got ' + chunks[0].pcmBuffer.byteLength);
    if (chunks[0].rms < 0.45 || chunks[0].rms > 0.55) throw new Error('Unexpected RMS: ' + chunks[0].rms);
    const view = new DataView(chunks[0].pcmBuffer);
    const firstSample = view.getInt16(0, true);
    if (firstSample < 16000 || firstSample > 16500) throw new Error('Unexpected PCM16 sample: ' + firstSample);
    console.log('WORKLET_OK', chunks.length, chunks[0].pcmBuffer.byteLength, firstSample);
    """
    res = subprocess.run([node_bin, "-e", js_harness], capture_output=True, text=True, check=True)
    assert "WORKLET_OK 1 1280" in res.stdout


def test_playground_origin_18080_ticket_and_ws_handshake() -> None:
    settings = Settings(
        offline_mode=True,
        allow_dev_auth=True,
        auth_secret="test-18080-secret",
    )
    app = create_app(settings=settings)
    client = TestClient(app)

    # Missing authentication rejected on /ws/ticket
    unauth_ticket = client.post(
        "/ws/ticket",
        headers={"Origin": "http://127.0.0.1:18080"},
    )
    assert unauth_ticket.status_code == 401

    # Invalid origin rejected on /ws/ticket
    token = app.state.auth_service.issue_dev_token("op-18080", role="operator")
    bad_origin_ticket = client.post(
        "/ws/ticket",
        headers={
            "Origin": "https://evil.example",
            "Authorization": f"Bearer {token}",
        },
    )
    assert bad_origin_ticket.status_code == 403

    # Authorized 18080 origin succeeds and completes browser-style WS handshake
    ok_ticket = client.post(
        "/ws/ticket",
        headers={
            "Origin": "http://127.0.0.1:18080",
            "Authorization": f"Bearer {token}",
        },
    )
    assert ok_ticket.status_code == 200
    ticket = ok_ticket.json()["ticket"]

    with client.websocket_connect(
        "/ws/live",
        headers={
            "Origin": "http://127.0.0.1:18080",
            "Sec-WebSocket-Protocol": f"vaniops.v1, vaniops-ticket.{ticket}",
        },
    ) as ws:
        assert ws.accepted_subprotocol == "vaniops.v1"
        ws.send_json({"type": "text_prompt", "text": "hello 18080"})
        tr = ws.receive_json()
        assert tr["type"] == "transcript"
        assert tr["simulated"] is True


def test_expired_token_rejected_on_ws_ticket() -> None:
    from app.auth import AuthService

    now = [1000.0]
    settings = Settings(offline_mode=True, allow_dev_auth=True, auth_secret="exp-tok-secret")
    auth = AuthService(settings, clock=lambda: now[0])
    app = create_app(settings=settings, auth_service=auth)
    client = TestClient(app)

    token = auth.issue_dev_token("op-exp", role="operator", ttl_seconds=10)
    now[0] = 1011.0
    resp = client.post(
        "/ws/ticket",
        headers={
            "Origin": "http://127.0.0.1:18080",
            "Authorization": f"Bearer {token}",
        },
    )
    assert resp.status_code == 401


def test_cloud_mode_rejects_dev_auth_endpoint() -> None:
    cloud_settings = Settings(
        deployment_mode="cloud",
        offline_mode=False,
        allow_dev_auth=False,
        cloud_auth_configured=True,
    )
    cloud_app = create_app(settings=cloud_settings)
    cloud_client = TestClient(cloud_app)
    assert (
        cloud_client.post("/auth/dev-token", json={"subject": "op-1", "role": "operator"}).status_code
        == 404
    )


def test_playground_diagnostics_and_local_speaker_test_present(client: TestClient) -> None:
    idx = client.get("/")
    assert idx.status_code == 200
    for elem_id in (
        "diagWsState",
        "diagConnectCount",
        "diagProviderMode",
        "diagMicPerm",
        "diagMicActive",
        "diagMicLevel",
        "diagInputRate",
        "diagResampledRate",
        "diagPcmFramesOut",
        "diagPcmBytesOut",
        "diagAudioFramesIn",
        "diagAudioBytesIn",
        "diagPlaybackState",
        "diagPlaybackDepth",
        "diagLastError",
        "btnTestSpeaker",
    ):
        assert elem_id in idx.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "playLocalTestTone" in js.text
    assert "sanitizeErrorText" in js.text


def test_playground_18081_disconnect_and_reconnect_with_fresh_ticket() -> None:
    import base64

    settings = Settings(offline_mode=True, allow_dev_auth=True, auth_secret="test-18081-secret")
    app = create_app(settings=settings)
    client = TestClient(app)
    token = app.state.auth_service.issue_dev_token("op-18081", role="operator")
    origin = "http://127.0.0.1:18081"

    t1 = client.post(
        "/ws/ticket",
        headers={"Origin": origin, "Authorization": f"Bearer {token}"},
    ).json()["ticket"]

    with client.websocket_connect(
        "/ws/live",
        headers={"Origin": origin, "Sec-WebSocket-Protocol": f"vaniops.v1, vaniops-ticket.{t1}"},
    ) as ws1:
        ws1.send_json({"type": "text_prompt", "text": "hello"})
        tr = ws1.receive_json()
        assert tr["simulated"] is True
        audio = ws1.receive_json()
        assert audio["type"] == "audio_out"
        assert audio["sample_rate"] == 24000
        assert audio["simulated"] is True
        assert base64.b64decode(audio["data"]) == b"\x00" * 64

    assert app.state.session_manager.active_count == 0

    # Replaying t1 must fail; issuing a fresh ticket t2 must succeed.
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/live",
            headers={"Origin": origin, "Sec-WebSocket-Protocol": f"vaniops.v1, vaniops-ticket.{t1}"},
        ):
            pass

    t2 = client.post(
        "/ws/ticket",
        headers={"Origin": origin, "Authorization": f"Bearer {token}"},
    ).json()["ticket"]

    with client.websocket_connect(
        "/ws/live",
        headers={"Origin": origin, "Sec-WebSocket-Protocol": f"vaniops.v1, vaniops-ticket.{t2}"},
    ) as ws2:
        assert ws2.accepted_subprotocol == "vaniops.v1"
        assert app.state.session_manager.active_count == 1
    assert app.state.session_manager.active_count == 0



def test_m5_operator_console_split_screen_and_noise_sim_present() -> None:
    app = create_app(settings=Settings())
    client = TestClient(app)

    idx = client.get("/")
    assert idx.status_code == 200
    for elem_id in ("citationCard", "cmmsBoard", "btnNoiseSim", "btnRefreshState", "noiseBadge"):
        assert elem_id in idx.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    for fn_name in ("toggleShopNoiseSimulator", "refreshEnterpriseState", "updateCitationFromToolEvent"):
        assert fn_name in js.text
