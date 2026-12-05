"""Tests for M1.3 authentication, RBAC, CORS, and safe error handling."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.audit import AuditLogger
from app.auth import AuthorizationError, AuthService, require_role
from app.config import Settings
from app.factory import create_app
from app.repository import InMemoryEnterpriseRepository


def test_health_endpoint_works_locally(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["offline_mode"] is True
    assert body["project"] == "vaniops-hackathon"
    assert body["write_tools_enabled"] is False


def test_unauthorized_state_requests_rejected(client: TestClient) -> None:
    assert client.get("/state").status_code == 401
    assert client.get("/state", headers={"Authorization": "Basic abc"}).status_code == 401
    assert client.get("/state", headers={"Authorization": "Bearer invalid.token.here"}).status_code == 401


def test_authorized_state_request_returns_bounded_synthetic_data(
    client: TestClient,
    operator_token: str,
) -> None:
    resp = client.get("/state", headers={"Authorization": f"Bearer {operator_token}"})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["knowledge"]) > 0
    assert len(body["inventory"]) > 0
    assert len(body["work_orders"]) > 0


def test_expired_authentication_rejected(offline_settings: Settings) -> None:
    now = [1000.0]
    auth = AuthService(offline_settings, clock=lambda: now[0])
    app = create_app(settings=offline_settings, auth_service=auth)
    client = TestClient(app)

    token = auth.issue_dev_token("op-expired", role="operator", ttl_seconds=60)
    assert client.get("/state", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    # Advance clock past expiry
    now[0] = 1061.0
    assert client.get("/state", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_dev_token_endpoint_works_only_in_offline_dev_mode(client: TestClient) -> None:
    resp = client.post("/auth/dev-token", json={"subject": "op-99", "role": "operator"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["token_type"] == "bearer"
    assert data["role"] == "operator"
    assert data["access_token"].startswith("v1.")

    # When allow_dev_auth is False, /auth/dev-token must not be registered.
    no_dev_settings = Settings(offline_mode=True, allow_dev_auth=False)
    no_dev_app = create_app(settings=no_dev_settings)
    no_dev_client = TestClient(no_dev_app)
    assert no_dev_client.post("/auth/dev-token", json={"subject": "op-99", "role": "operator"}).status_code == 404


def test_cors_blocks_wildcard_and_disallowed_origin(client: TestClient) -> None:
    allowed = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"

    disallowed = client.options(
        "/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert disallowed.headers.get("access-control-allow-origin") is None


def test_internal_exceptions_do_not_leak_sensitive_information(
    offline_settings: Settings,
) -> None:
    class FailingRepo(InMemoryEnterpriseRepository):
        async def list_knowledge_chunks(self, limit: int = 15):
            raise RuntimeError("SECRET_DB_CONNECTION_STRING=postgres://user:pass@host/db")

    audit = AuditLogger()
    app = create_app(settings=offline_settings, repository=FailingRepo(), audit_logger=audit)
    client = TestClient(app, raise_server_exceptions=False)
    token = app.state.auth_service.issue_dev_token("op-1", role="operator")

    resp = client.get("/state", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 500
    body = resp.json()
    assert body["error"] == "INTERNAL_ERROR"
    assert "SECRET_DB_CONNECTION_STRING" not in resp.text
    assert "postgres://" not in resp.text


def test_audit_logger_redacts_secrets() -> None:
    audit = AuditLogger()
    event = audit.emit(
        "test_event",
        details={"token": "super-secret-token", "nested": {"authorization": "Bearer xyz"}, "safe": "ok"},
    )
    assert event.details["token"] == "[REDACTED]"
    assert event.details["nested"]["authorization"] == "[REDACTED]"
    assert event.details["safe"] == "ok"


def test_operator_cannot_grant_supervisor_privileges(test_app, operator_token: str) -> None:
    auth: AuthService = test_app.state.auth_service
    principal = auth.verify_token(operator_token)
    assert principal.role == "operator"
    with pytest.raises(AuthorizationError):
        require_role(principal, ("supervisor",))


def test_cloud_demo_passcode_auth_and_fail_closed_without_secrets() -> None:
    # Missing secrets in cloud mode must fail closed
    unconfigured_cloud = Settings(
        deployment_mode="cloud",
        offline_mode=False,
        allow_dev_auth=False,
        cloud_auth_configured=True,
        auth_secret="",
        demo_passcode="",
    )
    app_unconfigured = create_app(settings=unconfigured_cloud)
    client_unconfigured = TestClient(app_unconfigured)
    assert client_unconfigured.get("/health").json()["auth_mode"] == "disabled"
    assert client_unconfigured.post("/auth/demo-login", json={"subject": "op", "role": "operator", "passcode": "x"}).status_code == 404

    # Configured Secret Manager secrets enable /auth/demo-login and keep /auth/dev-token disabled
    configured_cloud = Settings(
        deployment_mode="cloud",
        offline_mode=False,
        allow_dev_auth=False,
        cloud_auth_configured=True,
        auth_secret="test-cloud-secret-at-least-16-chars",
        demo_passcode="demo-pass-1234",
    )
    app_cloud = create_app(settings=configured_cloud)
    client_cloud = TestClient(app_cloud)
    assert client_cloud.get("/health").json()["auth_mode"] == "cloud_passcode"
    assert client_cloud.post("/auth/dev-token", json={"subject": "op", "role": "operator"}).status_code == 404

    bad_login = client_cloud.post(
        "/auth/demo-login",
        json={"subject": "op-cloud", "role": "operator", "passcode": "wrong-pass"},
    )
    assert bad_login.status_code == 401

    ok_login = client_cloud.post(
        "/auth/demo-login",
        json={"subject": "op-cloud", "role": "operator", "passcode": "demo-pass-1234"},
    )
    assert ok_login.status_code == 200
    token = ok_login.json()["access_token"]
    state_resp = client_cloud.get("/state", headers={"Authorization": f"Bearer {token}"})
    assert state_resp.status_code == 200
