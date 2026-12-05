"""HTTP and WebSocket route handlers for VaniOps (Milestone M2)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, WebSocket, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.audit import AuditLogger
from app.auth import (
    AuthenticationError,
    AuthorizationError,
    AuthPrincipal,
    AuthService,
    ConnectionTicketStore,
    extract_ticket_from_subprotocols,
    is_origin_allowed,
    require_role,
)
from app.config import Settings
from app.confirmation import ConfirmationStateMachine
from app.repository import EnterpriseRepository
from app.voice_provider import VoiceProvider
from app.ws_session import SessionManager, run_voice_session

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class DevTokenRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=64)
    role: Literal["operator", "supervisor"] = "operator"


class DemoLoginRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=64)
    role: Literal["operator", "supervisor"] = "operator"
    passcode: str = Field(min_length=1, max_length=128)


def build_router(
    *,
    settings: Settings,
    auth_service: AuthService,
    ticket_store: ConnectionTicketStore,
    repository: EnterpriseRepository,
    voice_provider: VoiceProvider,
    session_manager: SessionManager,
    audit_logger: AuditLogger,
    confirmation_machine: ConfirmationStateMachine | None = None,
) -> APIRouter:
    router = APIRouter()

    def get_current_principal(
        authorization: str | None = Header(default=None),
    ) -> AuthPrincipal:
        try:
            return auth_service.verify_bearer_header(authorization)
        except AuthenticationError:
            audit_logger.emit("auth_rejected", details={"surface": "http"})
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid, expired, or missing authentication credentials.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @router.get("/")
    async def playground_index() -> FileResponse:
        return FileResponse(_STATIC_DIR / "index.html")

    @router.get("/health")
    async def health() -> dict[str, object]:
        auth_mode = (
            "cloud_passcode"
            if auth_service.cloud_demo_auth_enabled
            else ("dev_local" if auth_service.dev_auth_enabled else "disabled")
        )
        return {
            "status": "ok",
            "offline_mode": settings.offline_mode,
            "voice_provider_mode": settings.voice_provider_mode,
            "allow_live_model_calls": settings.allow_live_model_calls,
            "project": settings.gcp_project_id,
            "model": settings.gemini_live_model,
            "write_tools_enabled": settings.enable_write_tools,
            "auth_mode": auth_mode,
        }

    @router.get("/state")
    async def get_state(
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, object]:
        try:
            require_role(principal, ("operator", "supervisor"))
        except AuthorizationError:
            audit_logger.emit(
                "auth_forbidden",
                actor_id=principal.subject,
                actor_role=principal.role,
                details={"surface": "http", "endpoint": "/state"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions.",
            )

        limit = settings.max_state_items
        knowledge = await repository.list_knowledge_chunks(limit=limit)
        work_orders = await repository.list_work_orders(limit=limit)
        inventory = await repository.list_spare_inventory(limit=limit)
        return {
            "knowledge": knowledge,
            "work_orders": work_orders,
            "inventory": inventory,
        }

    @router.post("/ws/ticket")
    async def issue_ws_ticket(
        request: Request,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, object]:
        try:
            require_role(principal, ("operator", "supervisor"))
        except AuthorizationError:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions.",
            )
        origin = request.headers.get("origin")
        if not is_origin_allowed(origin, settings.allowed_origins):
            audit_logger.emit(
                "ws_ticket_rejected",
                actor_id=principal.subject,
                actor_role=principal.role,
                details={"reason": "disallowed_origin"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Origin not allowed.",
            )
        ticket = ticket_store.issue(principal, origin)  # type: ignore[arg-type]
        audit_logger.emit(
            "ws_ticket_issued",
            actor_id=principal.subject,
            actor_role=principal.role,
            details={"expires_in": settings.ws_ticket_ttl_seconds},
        )
        return {
            "ticket": ticket,
            "expires_in": settings.ws_ticket_ttl_seconds,
            "subprotocol": "vaniops.v1",
        }

    if auth_service.dev_auth_enabled:

        @router.post("/auth/dev-token")
        async def issue_dev_token(body: DevTokenRequest) -> dict[str, object]:
            try:
                token = auth_service.issue_dev_token(body.subject, body.role)
            except AuthenticationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=str(exc),
                )
            return {
                "access_token": token,
                "token_type": "bearer",
                "role": body.role,
                "expires_in": settings.auth_token_ttl_seconds,
            }

    if auth_service.cloud_demo_auth_enabled:

        @router.post("/auth/demo-login")
        async def cloud_demo_login(body: DemoLoginRequest) -> dict[str, object]:
            try:
                token = auth_service.issue_cloud_demo_token(
                    body.subject, body.role, body.passcode
                )
            except AuthenticationError:
                audit_logger.emit(
                    "cloud_demo_login_rejected",
                    actor_id=body.subject,
                    details={"surface": "http"},
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid demo passcode or credentials.",
                )
            audit_logger.emit(
                "cloud_demo_login_succeeded",
                actor_id=body.subject,
                actor_role=body.role,
                details={"surface": "http"},
            )
            return {
                "access_token": token,
                "token_type": "bearer",
                "role": body.role,
                "expires_in": settings.auth_token_ttl_seconds,
            }

    @router.websocket("/ws/live")
    async def live_voice_proxy(websocket: WebSocket) -> None:
        # Never allow credentials or tickets in URL query parameters.
        if any(k in websocket.query_params for k in ("token", "auth", "authorization", "ticket")):
            audit_logger.emit(
                "ws_rejected",
                details={"reason": "credentials_in_url_forbidden"},
            )
            await websocket.close(code=1008, reason="Credentials in URL are forbidden")
            return

        origin = websocket.headers.get("origin")
        if not is_origin_allowed(origin, settings.allowed_origins):
            audit_logger.emit(
                "ws_rejected",
                details={"reason": "disallowed_origin"},
            )
            await websocket.close(code=1008, reason="Origin not allowed")
            return

        negotiated_subprotocol, subprotocol_ticket = extract_ticket_from_subprotocols(
            websocket.headers.get("sec-websocket-protocol")
        )

        try:
            if subprotocol_ticket is not None:
                principal = ticket_store.consume(subprotocol_ticket, origin)
            else:
                principal = auth_service.verify_bearer_header(
                    websocket.headers.get("authorization")
                )
            require_role(principal, ("operator", "supervisor"))
        except (AuthenticationError, AuthorizationError):
            audit_logger.emit(
                "auth_rejected",
                details={"surface": "websocket"},
            )
            await websocket.close(code=1008, reason="Unauthorized")
            return

        try:
            slot = await session_manager.acquire(principal.subject)
        except RuntimeError as exc:
            audit_logger.emit(
                "ws_rejected",
                actor_id=principal.subject,
                actor_role=principal.role,
                details={"reason": str(exc)},
            )
            await websocket.close(code=1013, reason="Session capacity reached")
            return

        await websocket.accept(subprotocol=negotiated_subprotocol)
        await run_voice_session(
            websocket=websocket,
            principal=principal,
            slot=slot,
            settings=settings,
            provider=voice_provider,
            session_manager=session_manager,
            audit_logger=audit_logger,
            confirmation_machine=confirmation_machine,
        )

    return router
