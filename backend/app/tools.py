"""Enterprise tool interfaces and safety-gated registry (Milestone M2).

Only read-only lookup tools are exposed in ``GEMINI_ACTIVE_TOOL_DECLARATIONS``.
All write-capable tools remain disabled and return structured ``DISABLED``
responses with ``retryable: False`` without mutating any repository.
"""

from __future__ import annotations

from typing import Any

from app.audit import AuditLogger
from app.auth import AuthPrincipal
from app.config import Settings
from app.confirmation import ConfirmationStateMachine, Priority
from app.repository import EnterpriseRepository

MAX_KNOWLEDGE_QUERY_LEN = 200
MAX_INVENTORY_QUERY_LEN = 100

DISABLED_WRITE_TOOLS: frozenset[str] = frozenset({
    "create_work_order",
    "save_spoken_resolution_sop",
    "deduct_spare_inventory",
})

GEMINI_ACTIVE_TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "search_enterprise_knowledge",
        "description": (
            "Search English OEM manuals, SOPs, and past incident tickets for troubleshooting steps. "
            "Returns matching excerpts with source document and page citations, or NOT_FOUND."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Fault code, symptom, or equipment query (2-200 characters)",
                }
            },
            "required": ["query"],
        },
    },
    {
        "name": "check_spare_inventory",
        "description": (
            "Check spare part availability and bay location by SKU or part name. "
            "Returns matching inventory items or NOT_FOUND."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "sku_or_part": {
                    "type": "STRING",
                    "description": "SKU code or part name such as SV-88 or solenoid valve (2-100 characters)",
                }
            },
            "required": ["sku_or_part"],
        },
    },
]

GEMINI_WRITE_TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "create_work_order",
        "description": (
            "Stage a work order draft for an asset and optional spare SKU. "
            "Never commits immediately: returns a read-back summary that MUST be spoken to the operator "
            "before calling confirm_work_order on a subsequent turn."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "asset_id": {"type": "STRING", "description": "Machine/asset identifier (e.g., CNC-04)"},
                "issue_summary": {"type": "STRING", "description": "Concise description of the fault or repair"},
                "reserved_sku": {"type": "STRING", "description": "Optional spare part SKU to reserve (e.g., SV-88)"},
                "priority": {"type": "STRING", "description": "LOW, MEDIUM, HIGH, or CRITICAL"},
            },
            "required": ["asset_id", "issue_summary"],
        },
    },
    {
        "name": "confirm_work_order",
        "description": (
            "Commit a previously staged work order draft ONLY AFTER spoken read-back completed "
            "and the operator explicitly confirmed in a subsequent turn."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "draft_id": {"type": "STRING", "description": "Draft ID returned by create_work_order"},
            },
            "required": ["draft_id"],
        },
    },
    {
        "name": "save_spoken_resolution_sop",
        "description": (
            "Save a technician-reported resolution note as PENDING_SUPERVISOR_REVIEW (never auto-published)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "asset_id": {"type": "STRING", "description": "Machine/asset identifier"},
                "resolution_summary": {"type": "STRING", "description": "Spoken summary of how the fault was fixed"},
            },
            "required": ["asset_id", "resolution_summary"],
        },
    },
]


class EnterpriseToolRegistry:
    """Executes validated enterprise tools and enforces M4 two-phase write safety."""

    def __init__(
        self,
        repository: EnterpriseRepository,
        settings: Settings,
        audit_logger: AuditLogger,
        confirmation_machine: ConfirmationStateMachine | None = None,
    ) -> None:
        self._repo = repository
        self._settings = settings
        self._audit = audit_logger
        self._confirmation = confirmation_machine or ConfirmationStateMachine()

    @property
    def confirmation_machine(self) -> ConfirmationStateMachine:
        return self._confirmation

    def get_active_tool_declarations(self) -> list[dict[str, Any]]:
        if self._settings.enable_write_tools:
            return [*GEMINI_ACTIVE_TOOL_DECLARATIONS, *GEMINI_WRITE_TOOL_DECLARATIONS]
        return list(GEMINI_ACTIVE_TOOL_DECLARATIONS)

    async def search_enterprise_knowledge(self, query: Any) -> dict[str, Any]:
        if not isinstance(query, str):
            return {
                "status": "INVALID_INPUT",
                "retryable": False,
                "matches": [],
                "message": "Query must be a non-empty string.",
            }
        cleaned = query.strip()
        if len(cleaned) < 2 or len(cleaned) > MAX_KNOWLEDGE_QUERY_LEN:
            return {
                "status": "INVALID_INPUT",
                "retryable": False,
                "matches": [],
                "message": f"Query length must be between 2 and {MAX_KNOWLEDGE_QUERY_LEN} characters.",
            }

        matches = await self._repo.search_knowledge(
            cleaned, limit=self._settings.max_knowledge_results
        )
        if not matches:
            return {
                "status": "NOT_FOUND",
                "retryable": False,
                "matches": [],
                "message": "No matching enterprise knowledge documents found.",
            }

        structured = [
            {
                "id": item.get("id"),
                "source_doc": item.get("source_doc"),
                "section_ref": item.get("section_ref"),
                "page_ref": item.get("page_ref"),
                "language": item.get("language", "en"),
                "content_en": item.get("content_en"),
                "synthetic": bool(item.get("synthetic", False)),
            }
            for item in matches[: self._settings.max_knowledge_results]
        ]
        return {
            "status": "OK",
            "retryable": False,
            "count": len(structured),
            "message": f"Found {len(structured)} synthetic knowledge match(es).",
            "matches": structured,
        }

    async def check_spare_inventory(self, sku_or_part: Any) -> dict[str, Any]:
        if not isinstance(sku_or_part, str):
            return {
                "status": "INVALID_INPUT",
                "retryable": False,
                "inventory": [],
                "message": "sku_or_part must be a non-empty string.",
            }
        cleaned = sku_or_part.strip()
        if len(cleaned) < 2 or len(cleaned) > MAX_INVENTORY_QUERY_LEN:
            return {
                "status": "INVALID_INPUT",
                "retryable": False,
                "inventory": [],
                "message": f"sku_or_part length must be between 2 and {MAX_INVENTORY_QUERY_LEN} characters.",
            }

        matches = await self._repo.search_inventory(
            cleaned, limit=self._settings.max_inventory_results
        )
        if not matches:
            return {
                "status": "NOT_FOUND",
                "retryable": False,
                "inventory": [],
                "message": "No matching spare inventory items found.",
            }

        structured = [
            {
                "sku": item.get("sku"),
                "part_name": item.get("part_name"),
                "stock_qty": item.get("stock_qty"),
                "bay_location": item.get("bay_location"),
                "synthetic": bool(item.get("synthetic", False)),
            }
            for item in matches[: self._settings.max_inventory_results]
        ]
        return {
            "status": "OK",
            "retryable": False,
            "count": len(structured),
            "message": f"Found {len(structured)} synthetic inventory item(s).",
            "inventory": structured,
        }

    async def execute(
        self,
        name: str,
        args: dict[str, Any] | None,
        *,
        principal: AuthPrincipal | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        safe_args = args if isinstance(args, dict) else {}
        actor_id = principal.subject if principal else None
        actor_role = principal.role if principal else None

        if name == "deduct_spare_inventory":
            self._audit.emit(
                "tool_blocked",
                actor_id=actor_id,
                actor_role=actor_role,
                session_id=session_id,
                details={"tool": name, "reason": "STANDALONE_DEDUCTION_FORBIDDEN"},
            )
            return {
                "status": "DISABLED",
                "retryable": False,
                "code": "STANDALONE_DEDUCTION_FORBIDDEN",
                "tool": name,
                "message": "Standalone inventory deduction is forbidden; stock is reserved atomically via confirmed work orders.",
            }

        if not self._settings.enable_write_tools and name in (DISABLED_WRITE_TOOLS | {"confirm_work_order"}):
            self._audit.emit(
                "tool_blocked",
                actor_id=actor_id,
                actor_role=actor_role,
                session_id=session_id,
                details={"tool": name, "reason": "WRITE_OPERATIONS_DISABLED_M1"},
            )
            return {
                "status": "DISABLED",
                "retryable": False,
                "code": "WRITE_OPERATIONS_DISABLED_M1",
                "tool": name,
                "message": (
                    f"Tool '{name}' is disabled until write tools are explicitly enabled."
                ),
            }

        if name == "search_enterprise_knowledge":
            result = await self.search_enterprise_knowledge(safe_args.get("query"))
        elif name == "check_spare_inventory":
            result = await self.check_spare_inventory(safe_args.get("sku_or_part"))
        elif name == "create_work_order":
            result = await self._stage_work_order(safe_args, principal=principal, session_id=session_id)
        elif name == "confirm_work_order":
            result = await self._commit_work_order(safe_args, principal=principal, session_id=session_id)
        elif name == "save_spoken_resolution_sop":
            result = await self._save_pending_sop(safe_args, principal=principal, session_id=session_id)
        else:
            self._audit.emit(
                "tool_blocked",
                actor_id=actor_id,
                actor_role=actor_role,
                session_id=session_id,
                details={"tool": name, "reason": "UNKNOWN_OR_UNPERMITTED_TOOL"},
            )
            return {
                "status": "REJECTED",
                "retryable": False,
                "code": "UNKNOWN_TOOL",
                "tool": name,
                "message": f"Tool '{name}' is not registered.",
            }

        self._audit.emit(
            "tool_executed",
            actor_id=actor_id,
            actor_role=actor_role,
            session_id=session_id,
            details={"tool": name, "status": result.get("status")},
        )
        return result

    async def _stage_work_order(
        self,
        args: dict[str, Any],
        *,
        principal: AuthPrincipal | None,
        session_id: str | None,
    ) -> dict[str, Any]:
        if principal is None or not session_id:
            return {
                "status": "REJECTED",
                "retryable": False,
                "code": "AUTH_AND_SESSION_REQUIRED",
                "message": "Authenticated operator and active session are required.",
            }
        asset_id = str(args.get("asset_id") or "").strip()
        issue_summary = str(args.get("issue_summary") or "").strip()
        reserved_sku = str(args.get("reserved_sku") or "").strip() or None
        priority_raw = str(args.get("priority") or "MEDIUM").strip().upper()
        if priority_raw not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            priority_raw = "MEDIUM"
        if len(asset_id) < 2 or len(issue_summary) < 4:
            return {
                "status": "INVALID_INPUT",
                "retryable": False,
                "message": "asset_id (>=2 chars) and issue_summary (>=4 chars) are required.",
            }
        priority: Priority = priority_raw  # type: ignore[assignment]
        draft_or_replay = self._confirmation.create_draft(
            session_id=session_id,
            operator_id=principal.subject,
            asset_id=asset_id,
            issue_summary=issue_summary,
            reserved_sku=reserved_sku,
            priority=priority,
            idempotency_key=args.get("idempotency_key"),
        )
        if isinstance(draft_or_replay, dict):
            return draft_or_replay

        sku_clause = f" with spare part {draft_or_replay.reserved_sku}" if draft_or_replay.reserved_sku else ""
        readback_prompt = (
            f"Read-back: Asset {draft_or_replay.asset_id}, priority {draft_or_replay.priority}, "
            f"issue '{draft_or_replay.issue_summary}'{sku_clause}. "
            "Please confirm verbally to raise this work order."
        )
        self._audit.emit(
            "work_order_draft_staged",
            actor_id=principal.subject,
            actor_role=principal.role,
            session_id=session_id,
            details={"draft_id": draft_or_replay.draft_id, "payload_hash": draft_or_replay.payload_hash},
        )
        return {
            "status": "PENDING_READBACK_CONFIRMATION",
            "retryable": False,
            "draft_id": draft_or_replay.draft_id,
            "payload_hash": draft_or_replay.payload_hash,
            "readback_prompt": readback_prompt,
            "message": "Draft staged. Spoken read-back and subsequent user confirmation required before commit.",
        }

    async def _commit_work_order(
        self,
        args: dict[str, Any],
        *,
        principal: AuthPrincipal | None,
        session_id: str | None,
    ) -> dict[str, Any]:
        if principal is None or not session_id:
            return {
                "status": "REJECTED",
                "retryable": False,
                "code": "AUTH_AND_SESSION_REQUIRED",
                "message": "Authenticated operator and active session are required.",
            }
        draft_id = str(args.get("draft_id") or "").strip() or None
        draft, err = self._confirmation.consume_for_commit(
            session_id=session_id,
            operator_id=principal.subject,
            draft_id=draft_id,
        )
        if err or draft is None:
            self._audit.emit(
                "work_order_commit_rejected",
                actor_id=principal.subject,
                actor_role=principal.role,
                session_id=session_id,
                details={"reason": err, "draft_id": draft_id},
            )
            return {
                "status": "CONFIRMATION_REQUIRED",
                "retryable": False,
                "code": err,
                "message": f"Work order cannot be committed yet ({err}).",
            }

        commit_res = await self._repo.create_work_order_atomic(
            asset_id=draft.asset_id,
            issue_summary=draft.issue_summary,
            reserved_sku=draft.reserved_sku,
            priority=draft.priority,
            operator_id=principal.subject,
            session_id=session_id,
            payload_hash=draft.payload_hash,
            idempotency_key=draft.idempotency_key,
        )
        if commit_res.get("status") == "OK":
            self._confirmation.record_committed_result(draft.idempotency_key, commit_res)
            self._audit.emit(
                "work_order_committed",
                actor_id=principal.subject,
                actor_role=principal.role,
                session_id=session_id,
                details={
                    "wo_id": commit_res.get("work_order", {}).get("wo_id"),
                    "payload_hash": draft.payload_hash,
                    "reserved_sku": draft.reserved_sku,
                },
            )
        return commit_res

    async def _save_pending_sop(
        self,
        args: dict[str, Any],
        *,
        principal: AuthPrincipal | None,
        session_id: str | None,
    ) -> dict[str, Any]:
        if principal is None or not session_id:
            return {
                "status": "REJECTED",
                "retryable": False,
                "code": "AUTH_AND_SESSION_REQUIRED",
                "message": "Authenticated operator and active session are required.",
            }
        asset_id = str(args.get("asset_id") or "").strip()
        summary = str(args.get("resolution_summary") or "").strip()
        if len(asset_id) < 2 or len(summary) < 5:
            return {
                "status": "INVALID_INPUT",
                "retryable": False,
                "message": "asset_id and resolution_summary are required.",
            }
        entry = await self._repo.save_pending_sop(
            asset_id=asset_id,
            resolution_summary=summary,
            operator_id=principal.subject,
            session_id=session_id,
        )
        self._audit.emit(
            "pending_sop_staged",
            actor_id=principal.subject,
            actor_role=principal.role,
            session_id=session_id,
            details={"sop_id": entry.get("sop_id"), "status": entry.get("status")},
        )
        return {
            "status": "PENDING_SUPERVISOR_REVIEW",
            "retryable": False,
            "sop": entry,
            "message": "Resolution note saved for supervisor review (not auto-published).",
        }
