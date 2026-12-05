"""Centralized, validated configuration for VaniOps (Milestone M2).

Separates application environment, local authentication, repository selection,
voice provider selection, and permission to initiate live model calls while
enforcing strict project isolation to ``vaniops-hackathon``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal, Mapping

AUTHORIZED_GCP_PROJECT_ID = "vaniops-hackathon"
AUTHORIZED_GCP_PROJECT_NUMBER = "1019269652662"
AUTHORIZED_GCP_LOCATION = "us-central1"
AUTHORIZED_FIRESTORE_DATABASE = "(default)"

DEFAULT_GEMINI_LIVE_MODEL = "gemini-3.8-live"
SUPPORTED_GEMINI_FALLBACK_MODEL = "gemini-live-2.5-flash-native-audio"
SUPPORTED_GEMINI_LIVE_MODELS: frozenset[str] = frozenset({
    "gemini-3.8-live",
    "gemini-live-2.5-flash-native-audio",
    "gemini-2.5-flash-native-audio-preview-12-2025",
})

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
    "http://localhost:18080",
    "http://127.0.0.1:18080",
    "http://localhost:18081",
    "http://127.0.0.1:18081",
)

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

DeploymentMode = Literal["local", "cloud"]
RepositoryMode = Literal["synthetic_in_memory", "firestore"]
VoiceProviderMode = Literal["offline_mock", "gemini_live"]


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


def _parse_non_negative_int(raw: str | None, default: int, name: str) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc
    if val < 0:
        raise ConfigurationError(f"{name} cannot be negative, got {val}")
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

    # Authorized GCP isolation
    gcp_project_id: str = AUTHORIZED_GCP_PROJECT_ID
    gcp_project_number: str = AUTHORIZED_GCP_PROJECT_NUMBER
    gcp_location: str = AUTHORIZED_GCP_LOCATION
    firestore_database: str = AUTHORIZED_FIRESTORE_DATABASE
    quota_project_id: str = AUTHORIZED_GCP_PROJECT_ID
    gemini_live_model: str = DEFAULT_GEMINI_LIVE_MODEL

    # Separated concerns (M2)
    deployment_mode: DeploymentMode = "local"
    bind_host: str = "127.0.0.1"
    offline_mode: bool = True
    repository_mode: RepositoryMode = "synthetic_in_memory"
    voice_provider_mode: VoiceProviderMode = "offline_mock"
    allow_live_model_calls: bool = False
    enable_live_gemini: bool = False
    enable_cloud_firestore: bool = False
    enable_write_tools: bool = False

    # Authentication & tickets
    allow_dev_auth: bool = True
    auth_secret: str = ""
    demo_passcode: str = ""
    auth_token_ttl_seconds: int = 3600
    ws_ticket_ttl_seconds: int = 30
    max_ws_tickets: int = 100
    cloud_auth_configured: bool = False

    allowed_origins: tuple[str, ...] = field(default_factory=lambda: DEFAULT_ALLOWED_ORIGINS)

    # Audio & session limits
    input_audio_sample_rate_hz: int = 16000
    output_audio_sample_rate_hz: int = 24000
    input_audio_chunk_samples: int = 640
    input_audio_chunk_bytes: int = 1280
    max_session_duration_seconds: int = 180
    max_concurrent_sessions: int = 2
    max_sessions_per_operator: int = 1
    max_ws_message_bytes: int = 64 * 1024
    max_audio_chunk_bytes: int = 16 * 1024
    max_provider_retries: int = 0
    max_outbound_audio_queue: int = 32

    # Conservative defaults for first live test
    live_max_session_duration_seconds: int = 60
    live_max_concurrent_sessions: int = 1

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
        if self.gemini_live_model not in SUPPORTED_GEMINI_LIVE_MODELS:
            raise ConfigurationError(
                f"Unsupported Gemini Live model {self.gemini_live_model!r}. "
                f"Allowed: {sorted(SUPPORTED_GEMINI_LIVE_MODELS)}"
            )
        if self.deployment_mode == "cloud":
            if self.allow_dev_auth:
                raise ConfigurationError("Development-only authentication is forbidden in cloud mode.")
            if not self.cloud_auth_configured:
                raise ConfigurationError("Cloud mode requires configured cloud authentication (fail-closed).")
        if self.offline_mode:
            if self.enable_live_gemini or self.allow_live_model_calls or self.voice_provider_mode == "gemini_live":
                raise ConfigurationError("Live Gemini connections must be disabled in offline mode.")
            if self.enable_cloud_firestore or self.repository_mode == "firestore":
                raise ConfigurationError("Cloud Firestore must be disabled in offline mode.")
        if self.voice_provider_mode == "gemini_live" and not self.allow_live_model_calls:
            raise ConfigurationError(
                "voice_provider_mode='gemini_live' requires explicit allow_live_model_calls=True."
            )
        if self.allow_live_model_calls and self.deployment_mode == "local":
            if self.bind_host not in LOOPBACK_HOSTS:
                raise ConfigurationError(
                    f"Local live testing must bind to loopback only, got {self.bind_host!r}."
                )
        if self.repository_mode == "firestore" and not self.enable_cloud_firestore:
            raise ConfigurationError(
                "Firestore repository_mode='firestore' requires explicit enable_cloud_firestore=True."
            )
        if "*" in self.allowed_origins:
            raise ConfigurationError("Wildcard CORS/WebSocket origin '*' is forbidden.")

    @property
    def effective_max_session_duration_seconds(self) -> int:
        if self.voice_provider_mode == "gemini_live":
            return min(self.max_session_duration_seconds, self.live_max_session_duration_seconds)
        return self.max_session_duration_seconds

    @property
    def effective_max_concurrent_sessions(self) -> int:
        if self.voice_provider_mode == "gemini_live":
            return min(self.max_concurrent_sessions, self.live_max_concurrent_sessions)
        return self.max_concurrent_sessions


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


def validate_credential_quota_project(
    credentials: object,
    *,
    allow_cloud_service_account: bool = False,
) -> None:
    """Verify ADC/credential quota_project_id before permitting cloud operations."""
    quota_project = getattr(credentials, "quota_project_id", None)
    if quota_project == AUTHORIZED_GCP_PROJECT_ID:
        return
    if allow_cloud_service_account and quota_project is None:
        sa_email = str(getattr(credentials, "service_account_email", "") or "")
        allowed_sa_suffix = f"@{AUTHORIZED_GCP_PROJECT_ID}.iam.gserviceaccount.com"
        allowed_compute_sa = f"{AUTHORIZED_GCP_PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
        if sa_email == "default" or sa_email.endswith(allowed_sa_suffix) or sa_email == allowed_compute_sa:
            return
    raise ConfigurationError(
        f"Credential quota project {quota_project!r} does not match "
        f"authorized project {AUTHORIZED_GCP_PROJECT_ID!r}."
    )


def resolve_isolated_adc_path(env: Mapping[str, str] | None = None) -> str:
    """Resolve the isolated VaniOps ADC file under ``%LOCALAPPDATA%\\VaniOps\\gcloud``."""
    source = os.environ if env is None else env
    custom_dir = source.get("VANIOPS_GCLOUD_CONFIG_DIR", "").strip()
    if custom_dir:
        return os.path.join(custom_dir, "application_default_credentials.json")
    local_app_data = source.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return os.path.join(local_app_data, "VaniOps", "gcloud", "application_default_credentials.json")
    return os.path.join(os.path.expanduser("~"), ".config", "vaniops", "gcloud", "application_default_credentials.json")


def load_isolated_adc_credentials(
    *,
    adc_path: str | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[object, str]:
    """Load credentials strictly from the isolated VaniOps ADC file (never global gcloud)."""
    resolved_path = adc_path or resolve_isolated_adc_path(env)
    if not os.path.isfile(resolved_path):
        raise ConfigurationError(
            f"Isolated VaniOps ADC file not found at {resolved_path!r}. "
            "Do not use the global gcloud credential context."
        )
    import google.auth

    creds, project = google.auth.load_credentials_from_file(
        resolved_path,
        scopes=["https://www.googleapis.com/auth/cloud-platform"],
    )
    validate_credential_quota_project(creds)
    if project and project != AUTHORIZED_GCP_PROJECT_ID:
        raise ConfigurationError(
            f"Isolated ADC project {project!r} does not match {AUTHORIZED_GCP_PROJECT_ID!r}."
        )
    return creds, AUTHORIZED_GCP_PROJECT_ID


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Load and validate Settings from ``env`` (defaults to ``os.environ``)."""
    source = os.environ if env is None else env
    project_id = validate_project_environment(source)

    deployment_mode_raw = source.get("VANIOPS_DEPLOYMENT_MODE", "local").strip().lower()
    if deployment_mode_raw not in {"local", "cloud"}:
        raise ConfigurationError(f"Invalid VANIOPS_DEPLOYMENT_MODE: {deployment_mode_raw!r}")
    deployment_mode: DeploymentMode = deployment_mode_raw  # type: ignore[assignment]

    offline_mode = _parse_bool(source.get("VANIOPS_OFFLINE_MODE"), default=True)
    allow_live_model_calls = _parse_bool(source.get("VANIOPS_ALLOW_LIVE_MODEL_CALLS"), default=False)
    enable_live_gemini = _parse_bool(source.get("VANIOPS_ENABLE_LIVE_GEMINI"), default=allow_live_model_calls)

    voice_provider_raw = source.get(
        "VANIOPS_VOICE_PROVIDER",
        "gemini_live" if (not offline_mode and allow_live_model_calls) else "offline_mock",
    ).strip().lower()
    if voice_provider_raw not in {"offline_mock", "gemini_live"}:
        raise ConfigurationError(f"Invalid VANIOPS_VOICE_PROVIDER: {voice_provider_raw!r}")
    voice_provider_mode: VoiceProviderMode = voice_provider_raw  # type: ignore[assignment]

    repo_raw = source.get("VANIOPS_REPOSITORY_MODE", "synthetic_in_memory").strip().lower()
    if repo_raw not in {"synthetic_in_memory", "firestore"}:
        raise ConfigurationError(f"Invalid VANIOPS_REPOSITORY_MODE: {repo_raw!r}")
    repository_mode: RepositoryMode = repo_raw  # type: ignore[assignment]

    allow_dev_auth = _parse_bool(
        source.get("VANIOPS_ALLOW_DEV_AUTH"),
        default=(deployment_mode == "local"),
    )
    cloud_auth_configured = _parse_bool(
        source.get("VANIOPS_CLOUD_AUTH_CONFIGURED"),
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
    bind_host = source.get("VANIOPS_BIND_HOST", "127.0.0.1").strip() or "127.0.0.1"

    return Settings(
        gcp_project_id=project_id,
        gcp_project_number=AUTHORIZED_GCP_PROJECT_NUMBER,
        gcp_location=location,
        firestore_database=AUTHORIZED_FIRESTORE_DATABASE,
        quota_project_id=AUTHORIZED_GCP_PROJECT_ID,
        gemini_live_model=model,
        deployment_mode=deployment_mode,
        bind_host=bind_host,
        offline_mode=offline_mode,
        repository_mode=repository_mode,
        voice_provider_mode=voice_provider_mode,
        allow_live_model_calls=allow_live_model_calls,
        enable_live_gemini=enable_live_gemini,
        enable_cloud_firestore=enable_cloud_firestore,
        enable_write_tools=enable_write_tools,
        allow_dev_auth=allow_dev_auth,
        auth_secret=source.get("VANIOPS_AUTH_SECRET", ""),
        demo_passcode=source.get("VANIOPS_DEMO_PASSCODE", ""),
        auth_token_ttl_seconds=_parse_positive_int(
            source.get("VANIOPS_AUTH_TOKEN_TTL_SECONDS"), 3600, "VANIOPS_AUTH_TOKEN_TTL_SECONDS"
        ),
        ws_ticket_ttl_seconds=_parse_positive_int(
            source.get("VANIOPS_WS_TICKET_TTL_SECONDS"), 30, "VANIOPS_WS_TICKET_TTL_SECONDS"
        ),
        max_ws_tickets=_parse_positive_int(
            source.get("VANIOPS_MAX_WS_TICKETS"), 100, "VANIOPS_MAX_WS_TICKETS"
        ),
        cloud_auth_configured=cloud_auth_configured,
        allowed_origins=_parse_origins(source.get("VANIOPS_ALLOWED_ORIGINS")),
        max_session_duration_seconds=_parse_positive_int(
            source.get("VANIOPS_MAX_SESSION_DURATION_SECONDS"), 180, "VANIOPS_MAX_SESSION_DURATION_SECONDS"
        ),
        live_max_session_duration_seconds=_parse_positive_int(
            source.get("VANIOPS_LIVE_MAX_SESSION_DURATION_SECONDS"), 60, "VANIOPS_LIVE_MAX_SESSION_DURATION_SECONDS"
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
        max_provider_retries=_parse_non_negative_int(
            source.get("VANIOPS_MAX_PROVIDER_RETRIES"), 0, "VANIOPS_MAX_PROVIDER_RETRIES"
        ),
    )
