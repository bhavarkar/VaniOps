"""Centralized, validated configuration for VaniOps (Milestone M1).

Enforces strict project isolation to ``vaniops-hackathon``, defaults to
offline development mode, and prevents silent fallback to unrelated
Google Cloud projects.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

AUTHORIZED_GCP_PROJECT_ID = "vaniops-hackathon"
AUTHORIZED_GCP_PROJECT_NUMBER = "1019269652662"
AUTHORIZED_GCP_LOCATION = "us-central1"
AUTHORIZED_FIRESTORE_DATABASE = "(default)"
DEFAULT_GEMINI_LIVE_MODEL = "gemini-2.5-flash-native-audio-preview-12-2025"

_CONFLICTING_PROJECT_ENV_VARS = (
    "GCP_PROJECT_ID",
    "GOOGLE_CLOUD_PROJECT",
    "GCLOUD_PROJECT",
    "CLOUDSDK_CORE_PROJECT",
    "GOOGLE_CLOUD_QUOTA_PROJECT",
)

DEFAULT_ALLOWED_ORIGINS: tuple[str, ...] = (
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8080",
    "http://127.0.0.1:8080",
)


class ConfigurationError(ValueError):
    """Raised when environment or application configuration violates safety rules."""


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in {"1", "true", "yes", "on"}:
        return True
    if val in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"Invalid boolean configuration value: {raw!r}")


def _parse_positive_int(raw: str | None, default: int, name: str) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc
    if val <= 0:
        raise ConfigurationError(f"{name} must be positive, got {val}")
    return val


def _parse_origins(raw: str | None) -> tuple[str, ...]:
    if raw is None or raw.strip() == "":
        return DEFAULT_ALLOWED_ORIGINS
    origins = tuple(o.strip().rstrip("/") for o in raw.split(",") if o.strip())
    if not origins:
        raise ConfigurationError("VANIOPS_ALLOWED_ORIGINS cannot be empty.")
    if "*" in origins:
        raise ConfigurationError("Wildcard '*' origin is forbidden.")
    return origins


@dataclass(frozen=True)
class Settings:
    """Validated immutable runtime settings for VaniOps."""

    gcp_project_id: str = AUTHORIZED_GCP_PROJECT_ID
    gcp_project_number: str = AUTHORIZED_GCP_PROJECT_NUMBER
    gcp_location: str = AUTHORIZED_GCP_LOCATION
    firestore_database: str = AUTHORIZED_FIRESTORE_DATABASE
    quota_project_id: str = AUTHORIZED_GCP_PROJECT_ID
    gemini_live_model: str = DEFAULT_GEMINI_LIVE_MODEL

    offline_mode: bool = True
    enable_live_gemini: bool = False
    enable_cloud_firestore: bool = False
    enable_write_tools: bool = False

    allow_dev_auth: bool = True
    auth_secret: str = ""
    auth_token_ttl_seconds: int = 3600
    cloud_auth_configured: bool = False

    allowed_origins: tuple[str, ...] = field(default_factory=lambda: DEFAULT_ALLOWED_ORIGINS)

    max_session_duration_seconds: int = 180
    max_concurrent_sessions: int = 2
    max_sessions_per_operator: int = 1
    max_ws_message_bytes: int = 64 * 1024
    max_audio_chunk_bytes: int = 16 * 1024
    max_provider_retries: int = 1

    max_state_items: int = 15
    max_knowledge_results: int = 3
    max_inventory_results: int = 5

    def __post_init__(self) -> None:
        if self.gcp_project_id != AUTHORIZED_GCP_PROJECT_ID:
            raise ConfigurationError(
                f"Unauthorized GCP project {self.gcp_project_id!r}. "
                f"Only {AUTHORIZED_GCP_PROJECT_ID!r} is permitted."
            )
        if self.quota_project_id != AUTHORIZED_GCP_PROJECT_ID:
            raise ConfigurationError(
                f"Unauthorized quota project {self.quota_project_id!r}. "
                f"Only {AUTHORIZED_GCP_PROJECT_ID!r} is permitted."
            )
        if self.offline_mode:
            if self.enable_live_gemini:
                raise ConfigurationError("Live Gemini connections must be disabled in offline mode.")
            if self.enable_cloud_firestore:
                raise ConfigurationError("Cloud Firestore must be disabled in offline mode.")
        else:
            if self.allow_dev_auth:
                raise ConfigurationError("Development-only authentication is forbidden in cloud mode.")
            if not self.cloud_auth_configured:
                raise ConfigurationError("Cloud mode requires configured cloud authentication (fail-closed).")
        if self.enable_write_tools:
            raise ConfigurationError("Write tools are disabled in Milestone M1.")
        if "*" in self.allowed_origins:
            raise ConfigurationError("Wildcard CORS/WebSocket origin '*' is forbidden.")


def validate_project_environment(env: Mapping[str, str]) -> str:
    """Validate that no environment variable targets an unauthorized GCP project."""
    seen_values: dict[str, str] = {}
    for var in _CONFLICTING_PROJECT_ENV_VARS:
        val = env.get(var)
        if val is not None and val.strip() != "":
            cleaned = val.strip()
            seen_values[var] = cleaned
            if cleaned != AUTHORIZED_GCP_PROJECT_ID:
                raise ConfigurationError(
                    f"Environment variable {var}={cleaned!r} targets an unauthorized project. "
                    f"Only {AUTHORIZED_GCP_PROJECT_ID!r} is allowed."
                )

    distinct = set(seen_values.values())
    if len(distinct) > 1:
        raise ConfigurationError(
            f"Conflicting project environment variables detected: {seen_values}"
        )
    return AUTHORIZED_GCP_PROJECT_ID


def validate_credential_quota_project(credentials: object) -> None:
    """Verify ADC/credential quota_project_id before permitting cloud operations."""
    quota_project = getattr(credentials, "quota_project_id", None)
    if quota_project != AUTHORIZED_GCP_PROJECT_ID:
        raise ConfigurationError(
            f"Credential quota project {quota_project!r} does not match "
            f"authorized project {AUTHORIZED_GCP_PROJECT_ID!r}."
        )


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Load and validate Settings from ``env`` (defaults to ``os.environ``)."""
    source = os.environ if env is None else env
    project_id = validate_project_environment(source)

    offline_mode = _parse_bool(source.get("VANIOPS_OFFLINE_MODE"), default=True)
    allow_dev_auth = _parse_bool(
        source.get("VANIOPS_ALLOW_DEV_AUTH"),
        default=offline_mode,
    )
    cloud_auth_configured = _parse_bool(
        source.get("VANIOPS_CLOUD_AUTH_CONFIGURED"),
        default=False,
    )
    enable_live_gemini = _parse_bool(
        source.get("VANIOPS_ENABLE_LIVE_GEMINI"),
        default=False,
    )
    enable_cloud_firestore = _parse_bool(
        source.get("VANIOPS_ENABLE_CLOUD_FIRESTORE"),
        default=False,
    )
    enable_write_tools = _parse_bool(
        source.get("VANIOPS_ENABLE_WRITE_TOOLS"),
        default=False,
    )

    location = source.get("GCP_LOCATION", AUTHORIZED_GCP_LOCATION).strip() or AUTHORIZED_GCP_LOCATION
    model = source.get("GEMINI_LIVE_MODEL", DEFAULT_GEMINI_LIVE_MODEL).strip() or DEFAULT_GEMINI_LIVE_MODEL

    return Settings(
        gcp_project_id=project_id,
        gcp_project_number=AUTHORIZED_GCP_PROJECT_NUMBER,
        gcp_location=location,
        firestore_database=AUTHORIZED_FIRESTORE_DATABASE,
        quota_project_id=AUTHORIZED_GCP_PROJECT_ID,
        gemini_live_model=model,
        offline_mode=offline_mode,
        enable_live_gemini=enable_live_gemini,
        enable_cloud_firestore=enable_cloud_firestore,
        enable_write_tools=enable_write_tools,
        allow_dev_auth=allow_dev_auth,
        auth_secret=source.get("VANIOPS_AUTH_SECRET", ""),
        auth_token_ttl_seconds=_parse_positive_int(
            source.get("VANIOPS_AUTH_TOKEN_TTL_SECONDS"), 3600, "VANIOPS_AUTH_TOKEN_TTL_SECONDS"
        ),
        cloud_auth_configured=cloud_auth_configured,
        allowed_origins=_parse_origins(source.get("VANIOPS_ALLOWED_ORIGINS")),
        max_session_duration_seconds=_parse_positive_int(
            source.get("VANIOPS_MAX_SESSION_DURATION_SECONDS"), 180, "VANIOPS_MAX_SESSION_DURATION_SECONDS"
        ),
        max_concurrent_sessions=_parse_positive_int(
            source.get("VANIOPS_MAX_CONCURRENT_SESSIONS"), 2, "VANIOPS_MAX_CONCURRENT_SESSIONS"
        ),
        max_sessions_per_operator=_parse_positive_int(
            source.get("VANIOPS_MAX_SESSIONS_PER_OPERATOR"), 1, "VANIOPS_MAX_SESSIONS_PER_OPERATOR"
        ),
        max_ws_message_bytes=_parse_positive_int(
            source.get("VANIOPS_MAX_WS_MESSAGE_BYTES"), 64 * 1024, "VANIOPS_MAX_WS_MESSAGE_BYTES"
        ),
        max_audio_chunk_bytes=_parse_positive_int(
            source.get("VANIOPS_MAX_AUDIO_CHUNK_BYTES"), 16 * 1024, "VANIOPS_MAX_AUDIO_CHUNK_BYTES"
        ),
        max_provider_retries=_parse_positive_int(
            source.get("VANIOPS_MAX_PROVIDER_RETRIES"), 1, "VANIOPS_MAX_PROVIDER_RETRIES"
        ),
    )
