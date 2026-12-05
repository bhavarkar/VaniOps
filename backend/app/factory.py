"""FastAPI application factory with dependency injection (Milestone M2)."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.audit import AuditLogger
from app.auth import AuthService, ConnectionTicketStore
from app.config import Settings, load_settings
from app.repository import (
    EnterpriseRepository,
    FirestoreEnterpriseRepository,
    InMemoryEnterpriseRepository,
)
from app.routes import build_router
from app.tools import EnterpriseToolRegistry
from app.voice_provider import (
    OfflineMockVoiceProvider,
    VertexGeminiLiveProvider,
    VoiceProvider,
)
from app.ws_session import SessionManager

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def create_app(
    *,
    settings: Settings | None = None,
    repository: EnterpriseRepository | None = None,
    voice_provider: VoiceProvider | None = None,
    auth_service: AuthService | None = None,
    ticket_store: ConnectionTicketStore | None = None,
    audit_logger: AuditLogger | None = None,
) -> FastAPI:
    """Create a configured VaniOps FastAPI application without cloud side effects."""
    resolved_settings = settings or load_settings()
    resolved_audit = audit_logger or AuditLogger()
    resolved_auth = auth_service or AuthService(resolved_settings)
    resolved_tickets = ticket_store or ConnectionTicketStore(
        ttl_seconds=resolved_settings.ws_ticket_ttl_seconds,
        max_tickets=resolved_settings.max_ws_tickets,
    )

    if repository is not None:
        resolved_repo = repository
    elif resolved_settings.repository_mode == "synthetic_in_memory":
        resolved_repo = InMemoryEnterpriseRepository()
    else:
        resolved_repo = FirestoreEnterpriseRepository(resolved_settings)

    tool_registry = EnterpriseToolRegistry(
        repository=resolved_repo,
        settings=resolved_settings,
        audit_logger=resolved_audit,
    )

    if voice_provider is not None:
        resolved_provider = voice_provider
    elif resolved_settings.voice_provider_mode == "offline_mock":
        resolved_provider = OfflineMockVoiceProvider()
    else:
        resolved_provider = VertexGeminiLiveProvider(
            settings=resolved_settings,
            tool_registry=tool_registry,
            audit_logger=resolved_audit,
        )

    session_manager = SessionManager(resolved_settings)

    app = FastAPI(title="VaniOps Backend", version="0.2.0-m2")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.allowed_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    if _STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
        resolved_audit.emit("unhandled_http_error")
        return JSONResponse(
            status_code=500,
            content={
                "error": "INTERNAL_ERROR",
                "message": "An unexpected internal error occurred.",
            },
        )

    router = build_router(
        settings=resolved_settings,
        auth_service=resolved_auth,
        ticket_store=resolved_tickets,
        repository=resolved_repo,
        voice_provider=resolved_provider,
        session_manager=session_manager,
        audit_logger=resolved_audit,
        confirmation_machine=tool_registry.confirmation_machine,
    )
    app.include_router(router)

    # Expose dependencies on app.state for testing and inspection.
    app.state.settings = resolved_settings
    app.state.audit_logger = resolved_audit
    app.state.auth_service = resolved_auth
    app.state.ticket_store = resolved_tickets
    app.state.repository = resolved_repo
    app.state.voice_provider = resolved_provider
    app.state.session_manager = session_manager
    app.state.tool_registry = tool_registry

    return app
