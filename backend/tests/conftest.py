"""Shared pytest fixtures and cloud-isolation guardrails for M1 tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.audit import AuditLogger
from app.auth import AuthService
from app.config import Settings
from app.factory import create_app
from app.repository import InMemoryEnterpriseRepository
from app.voice_provider import OfflineMockVoiceProvider


@pytest.fixture(autouse=True)
def block_live_cloud_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure tests cannot silently call live Google Cloud or Firestore APIs."""
    import google.auth
    from google.cloud import firestore

    def _forbid_cloud(*_args, **_kwargs):
        raise AssertionError("Live Google Cloud API call attempted during offline M1 test!")

    monkeypatch.setattr(google.auth, "default", _forbid_cloud)
    monkeypatch.setattr(firestore, "Client", _forbid_cloud)


@pytest.fixture
def offline_settings() -> Settings:
    return Settings(
        offline_mode=True,
        allow_dev_auth=True,
        auth_secret="test-only-ephemeral-secret-not-for-prod",
        allowed_origins=("http://localhost:3000", "http://127.0.0.1:3000"),
    )


@pytest.fixture
def test_app(offline_settings: Settings):
    return create_app(
        settings=offline_settings,
        repository=InMemoryEnterpriseRepository(),
        voice_provider=OfflineMockVoiceProvider(),
        audit_logger=AuditLogger(),
    )


@pytest.fixture
def client(test_app) -> TestClient:
    return TestClient(test_app, raise_server_exceptions=False)


@pytest.fixture
def operator_token(test_app) -> str:
    auth: AuthService = test_app.state.auth_service
    return auth.issue_dev_token("op-101", role="operator")


@pytest.fixture
def supervisor_token(test_app) -> str:
    auth: AuthService = test_app.state.auth_service
    return auth.issue_dev_token("sup-201", role="supervisor")
