"""HTTP and WebSocket route handlers for VaniOps (Milestone M1)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, WebSocket, status
from pydantic import BaseModel, Field

from app.audit import AuditLogger
from app.auth import (
    AuthenticationError,
    AuthorizationError,
    AuthPrincipal,
    AuthService,
    is_origin_allowed,
    require_role,
)
from app.config import Settings
from app.repository import EnterpriseRepository
from app.voice_provider import VoiceProvider
from app.ws_session import SessionManager, run_voice_session


class DevTokenRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=64)
    role: Literal["operator", "supervisor"] = "operator"


def build_router(
    *,
    settings: Settings,
    auth_service: AuthService,
    repository: EnterpriseRepository,
    voice_provider: VoiceProvider,
    session_manager: SessionManager,
    audit_logger: AuditLogger,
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

    @router.get("/health")
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "offline_mode": settings.offline_mode,
            "project": settings.gcp_project_id,
            "model": settings.gemini_live_model,
            "write_tools_enabled": False,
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

    @router.websocket("/ws/live")
    async def live_voice_proxy(websocket: WebSocket) -> None:
        # Never allow credentials in URL query parameters.
        if any(k in websocket.query_params for k in ("token", "auth", "authorization")):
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

        try:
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

        await websocket.accept()
        await run_voice_session(
            websocket=websocket,
            principal=principal,
            slot=slot,
            settings=settings,
            provider=voice_provider,
            session_manager=session_manager,
            audit_logger=audit_logger,
        )

    return router
