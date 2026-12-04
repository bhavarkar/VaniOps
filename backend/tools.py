"""Legacy compatibility shim for ``backend/tools.py``.

No longer initializes a global Firestore client at import time.
All legacy write helpers are disabled in Milestone M1 and return structured
``DISABLED`` responses without mutating any repository.
"""

from __future__ import annotations

from typing import Any

from app.tools import (
    DISABLED_WRITE_TOOLS,
    GEMINI_ACTIVE_TOOL_DECLARATIONS,
    EnterpriseToolRegistry,
)

TOOL_DECLARATIONS = GEMINI_ACTIVE_TOOL_DECLARATIONS


def _disabled_response(tool_name: str) -> dict[str, Any]:
    return {
        "status": "DISABLED",
        "code": "WRITE_OPERATIONS_DISABLED_M1",
        "tool": tool_name,
        "message": (
            f"Tool '{tool_name}' is disabled in Milestone M1 until the M4 "
            "confirmation state machine and atomic transactions are implemented."
        ),
    }


def create_work_order(
    asset_id: str,
    issue_summary: str,
    reserved_sku: str,
    priority: str = "HIGH",
    confirmed_by_user: bool = False,
) -> dict[str, Any]:
    """Disabled legacy entry point; ignores ``confirmed_by_user``."""
    _ = (asset_id, issue_summary, reserved_sku, priority, confirmed_by_user)
    return _disabled_response("create_work_order")


def save_spoken_resolution_sop(wo_id: str, spoken_fix_summary: str) -> dict[str, Any]:
    """Disabled legacy entry point."""
    _ = (wo_id, spoken_fix_summary)
    return _disabled_response("save_spoken_resolution_sop")


def execute_tool(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Disabled legacy synchronous entry point; use ``EnterpriseToolRegistry``."""
    _ = args
    if name in DISABLED_WRITE_TOOLS:
        return _disabled_response(name)
    return {
        "status": "REJECTED",
        "code": "LEGACY_SYNC_ENTRY_DISABLED",
        "tool": name,
        "message": "Use dependency-injected EnterpriseToolRegistry.execute() instead.",
    }


__all__ = [
    "DISABLED_WRITE_TOOLS",
    "GEMINI_ACTIVE_TOOL_DECLARATIONS",
    "TOOL_DECLARATIONS",
    "EnterpriseToolRegistry",
    "create_work_order",
    "save_spoken_resolution_sop",
    "execute_tool",
]
