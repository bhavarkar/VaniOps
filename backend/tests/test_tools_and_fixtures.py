"""Tests for M1.4 disabled writes, M1.5 read-only tools, and synthetic fixtures."""

from __future__ import annotations

import asyncio

from app.audit import AuditLogger
from app.auth import AuthPrincipal
from app.config import Settings
from app.fixtures import load_synthetic_fixtures
from app.repository import InMemoryEnterpriseRepository
from app.tools import (
    DISABLED_WRITE_TOOLS,
    GEMINI_ACTIVE_TOOL_DECLARATIONS,
    EnterpriseToolRegistry,
)


def test_synthetic_fixtures_are_clearly_identified() -> None:
    fixtures = load_synthetic_fixtures()
    assert len(fixtures["knowledge_chunks"]) >= 1
    assert len(fixtures["spare_inventory"]) >= 1
    assert len(fixtures["work_orders"]) >= 1

    for collection_name, rows in fixtures.items():
        for row in rows:
            assert row.get("synthetic") is True, f"{collection_name} row missing synthetic=True"
            assert row.get("fixture_source") in {"m1_local_synthetic", "m2_local_synthetic"}


def test_unsafe_write_tools_excluded_from_gemini_declarations() -> None:
    declared_names = {tool["name"] for tool in GEMINI_ACTIVE_TOOL_DECLARATIONS}
    assert declared_names == {"search_enterprise_knowledge", "check_spare_inventory"}
    assert declared_names.isdisjoint(DISABLED_WRITE_TOOLS)


def test_disabled_write_tools_cannot_modify_data(offline_settings: Settings) -> None:
    async def _run() -> None:
        repo = InMemoryEnterpriseRepository()
        audit = AuditLogger()
        registry = EnterpriseToolRegistry(repo, offline_settings, audit)
        principal = AuthPrincipal(subject="op-1", role="operator", issued_at=100, expires_at=200)

        before_wo = await repo.list_work_orders()
        before_inv = await repo.list_spare_inventory()
        before_kb = await repo.list_knowledge_chunks()

        # Even with confirmed_by_user=True, model-supplied confirmation cannot authorize writes.
        wo_res = await registry.execute(
            "create_work_order",
            {
                "asset_id": "PRESS-01",
                "issue_summary": "Clamp failure",
                "reserved_sku": "SV-88",
                "priority": "HIGH",
                "confirmed_by_user": True,
            },
            principal=principal,
            session_id="sess-1",
        )
        assert wo_res["status"] == "DISABLED"
        assert wo_res["code"] == "WRITE_OPERATIONS_DISABLED_M1"

        sop_res = await registry.execute(
            "save_spoken_resolution_sop",
            {"wo_id": "WO-1", "spoken_fix_summary": "Replaced valve"},
            principal=principal,
            session_id="sess-1",
        )
        assert sop_res["status"] == "DISABLED"

        inv_res = await registry.execute(
            "deduct_spare_inventory",
            {"sku": "SV-88", "qty": 1},
            principal=principal,
            session_id="sess-1",
        )
        assert inv_res["status"] == "DISABLED"

        assert await repo.list_work_orders() == before_wo
        assert await repo.list_spare_inventory() == before_inv
        assert await repo.list_knowledge_chunks() == before_kb

    asyncio.run(_run())


def test_unknown_knowledge_query_returns_no_matches(offline_settings: Settings) -> None:
    repo = InMemoryEnterpriseRepository()
    registry = EnterpriseToolRegistry(repo, offline_settings, AuditLogger())

    unknown = asyncio.run(
        registry.execute("search_enterprise_knowledge", {"query": "quantum flux capacitor z999"})
    )
    assert unknown["status"] == "NOT_FOUND"
    assert unknown["matches"] == []


def test_known_knowledge_query_preserves_citations(offline_settings: Settings) -> None:
    repo = InMemoryEnterpriseRepository()
    registry = EnterpriseToolRegistry(repo, offline_settings, AuditLogger())

    found = asyncio.run(
        registry.execute("search_enterprise_knowledge", {"query": "E-402 solenoid valve"})
    )
    assert found["status"] == "OK"
    assert 1 <= len(found["matches"]) <= offline_settings.max_knowledge_results
    first = found["matches"][0]
    assert first["source_doc"]
    assert first["section_ref"]
    assert first["page_ref"]
    assert first["synthetic"] is True


def test_unknown_inventory_query_returns_no_matches(offline_settings: Settings) -> None:
    repo = InMemoryEnterpriseRepository()
    registry = EnterpriseToolRegistry(repo, offline_settings, AuditLogger())

    unknown = asyncio.run(
        registry.execute("check_spare_inventory", {"sku_or_part": "NONEXISTENT-PART-999"})
    )
    assert unknown["status"] == "NOT_FOUND"
    assert unknown["inventory"] == []


def test_known_inventory_query_bounded_and_accurate(offline_settings: Settings) -> None:
    repo = InMemoryEnterpriseRepository()
    registry = EnterpriseToolRegistry(repo, offline_settings, AuditLogger())

    found = asyncio.run(registry.execute("check_spare_inventory", {"sku_or_part": "SV-88"}))
    assert found["status"] == "OK"
    assert len(found["inventory"]) == 1
    assert found["inventory"][0]["sku"] == "SV-88"
    assert found["inventory"][0]["synthetic"] is True


def test_legacy_tools_shim_blocks_all_writes() -> None:
    import tools as legacy_tools

    assert legacy_tools.TOOL_DECLARATIONS == GEMINI_ACTIVE_TOOL_DECLARATIONS
    wo = legacy_tools.create_work_order("PRESS-01", "Fault", "SV-88", confirmed_by_user=True)
    assert wo["status"] == "DISABLED"
    assert wo["code"] == "WRITE_OPERATIONS_DISABLED_M1"

    sop = legacy_tools.save_spoken_resolution_sop("WO-1", "Fixed")
    assert sop["status"] == "DISABLED"

    exec_wo = legacy_tools.execute_tool("create_work_order", {"confirmed_by_user": True})
    assert exec_wo["status"] == "DISABLED"

    exec_read = legacy_tools.execute_tool("search_enterprise_knowledge", {"query": "E-402"})
    assert exec_read["status"] == "REJECTED"
    assert exec_read["code"] == "LEGACY_SYNC_ENTRY_DISABLED"
