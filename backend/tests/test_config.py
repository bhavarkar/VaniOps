"""Tests for M1.1 configuration, project isolation, and cloud-client safety."""

from __future__ import annotations

import asyncio
import importlib
from types import SimpleNamespace

import pytest

from app.config import (
    AUTHORIZED_GCP_PROJECT_ID,
    ConfigurationError,
    DEFAULT_GEMINI_LIVE_MODEL,
    Settings,
    load_settings,
    validate_credential_quota_project,
)
from app.repository import FirestoreEnterpriseRepository
from app.voice_provider import DisabledVertexLiveProvider


def test_authorized_project_accepted() -> None:
    settings = load_settings({"GCP_PROJECT_ID": AUTHORIZED_GCP_PROJECT_ID})
    assert settings.gcp_project_id == "vaniops-hackathon"
    assert settings.offline_mode is True
    assert settings.enable_live_gemini is False
    assert settings.enable_cloud_firestore is False
    assert settings.gemini_live_model == DEFAULT_GEMINI_LIVE_MODEL


@pytest.mark.parametrize(
    "env_key",
    [
        "GCP_PROJECT_ID",
        "GOOGLE_CLOUD_PROJECT",
        "GCLOUD_PROJECT",
        "CLOUDSDK_CORE_PROJECT",
        "GOOGLE_CLOUD_QUOTA_PROJECT",
    ],
)
def test_unauthorized_project_rejected(env_key: str) -> None:
    with pytest.raises(ConfigurationError, match="unauthorized project"):
        load_settings({env_key: "some-other-project"})


def test_conflicting_project_configuration_rejected() -> None:
    with pytest.raises(ConfigurationError, match="unauthorized project"):
        load_settings({
            "GCP_PROJECT_ID": "vaniops-hackathon",
            "GOOGLE_CLOUD_PROJECT": "rogue-project",
        })


def test_credential_quota_project_validation() -> None:
    valid_creds = SimpleNamespace(quota_project_id="vaniops-hackathon")
    validate_credential_quota_project(valid_creds)

    wrong_creds = SimpleNamespace(quota_project_id="other-project")
    with pytest.raises(ConfigurationError, match="quota project"):
        validate_credential_quota_project(wrong_creds)

    missing_creds = SimpleNamespace(quota_project_id=None)
    with pytest.raises(ConfigurationError, match="quota project"):
        validate_credential_quota_project(missing_creds)


def test_cloud_mode_fails_closed_without_cloud_auth() -> None:
    with pytest.raises(ConfigurationError, match="fail-closed"):
        Settings(
            deployment_mode="cloud",
            offline_mode=False,
            allow_dev_auth=False,
            cloud_auth_configured=False,
        )


def test_dev_auth_forbidden_in_cloud_mode() -> None:
    with pytest.raises(ConfigurationError, match="Development-only authentication"):
        Settings(
            deployment_mode="cloud",
            offline_mode=False,
            allow_dev_auth=True,
            cloud_auth_configured=True,
        )


def test_offline_mode_creates_no_cloud_clients_and_imports_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/nonexistent/creds.json")
    monkeypatch.setenv("VANIOPS_OFFLINE_MODE", "true")

    import main as main_module

    reloaded = importlib.reload(main_module)
    assert reloaded.app is not None
    assert reloaded.app.state.settings.offline_mode is True


def test_cloud_adapters_refuse_in_offline_mode(offline_settings: Settings) -> None:
    with pytest.raises(ConfigurationError, match="disabled"):
        FirestoreEnterpriseRepository(offline_settings)


def test_disabled_vertex_provider_refuses_in_offline_mode(offline_settings: Settings) -> None:
    from app.audit import AuditLogger
    from app.repository import InMemoryEnterpriseRepository
    from app.tools import EnterpriseToolRegistry

    audit = AuditLogger()
    registry = EnterpriseToolRegistry(InMemoryEnterpriseRepository(), offline_settings, audit)
    provider = DisabledVertexLiveProvider(offline_settings, registry, audit)
    with pytest.raises(ConfigurationError, match="disabled"):
        asyncio.run(provider.open_session(session_id="sess-test"))
