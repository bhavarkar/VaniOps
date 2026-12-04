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


class EnterpriseToolRegistry:
    """Executes validated read-only enterprise tools and blocks disabled writes."""

    def __init__(
        self,
        repository: EnterpriseRepository,
        settings: Settings,
        audit_logger: AuditLogger,
    ) -> None:
        self._repo = repository
        self._settings = settings
        self._audit = audit_logger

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

        if name in DISABLED_WRITE_TOOLS:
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
                    f"Tool '{name}' is disabled until the M4 confirmation state machine "
                    "and atomic transactions are implemented."
                ),
            }

        if name == "search_enterprise_knowledge":
            result = await self.search_enterprise_knowledge(safe_args.get("query"))
        elif name == "check_spare_inventory":
            result = await self.check_spare_inventory(safe_args.get("sku_or_part"))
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
