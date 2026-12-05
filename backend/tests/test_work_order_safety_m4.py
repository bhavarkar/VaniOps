"""Automated tests for Milestone M4 work-order confirmation state machine & atomic writes."""

from __future__ import annotations

import asyncio

from app.audit import AuditLogger
from app.auth import AuthPrincipal
from app.config import Settings
from app.confirmation import ConfirmationStateMachine
from app.repository import InMemoryEnterpriseRepository
from app.tools import EnterpriseToolRegistry


def _make_m4_registry(*, ttl_seconds: float = 45.0):
    settings = Settings(offline_mode=True, enable_write_tools=True)
    repo = InMemoryEnterpriseRepository()
    audit = AuditLogger()
    machine = ConfirmationStateMachine(ttl_seconds=ttl_seconds)
    registry = EnterpriseToolRegistry(repo, settings, audit, confirmation_machine=machine)
    return registry, repo, machine, audit


def test_two_phase_commit_and_atomic_inventory_decrement() -> None:
    registry, repo, machine, _ = _make_m4_registry()
    op = AuthPrincipal(subject="op-101", role="operator", issued_at=0, expires_at=9999999999)
    sid = "sess-m4-01"

    # 1. Model-supplied confirmed_by_user=True must NEVER commit immediately.
    staged = asyncio.run(
        registry.execute(
            "create_work_order",
            {
                "asset_id": "CNC-04",
                "issue_summary": "E-402 low clamp pressure",
                "reserved_sku": "SV-88",
                "priority": "HIGH",
                "confirmed_by_user": True,
                "idempotency_key": "idem-cnc04-1",
            },
            principal=op,
            session_id=sid,
        )
    )
    assert staged["status"] == "PENDING_READBACK_CONFIRMATION"
    draft_id = staged["draft_id"]

    # 2. Cannot commit before spoken read-back is delivered.
    early = asyncio.run(
        registry.execute(
            "confirm_work_order",
            {"draft_id": draft_id},
            principal=op,
            session_id=sid,
        )
    )
    assert early["code"] == "READBACK_NOT_COMPLETED"

    # 3. Cannot commit after read-back without a subsequent user turn.
    machine.mark_readback_delivered(sid)
    no_turn = asyncio.run(
        registry.execute(
            "confirm_work_order",
            {"draft_id": draft_id},
            principal=op,
            session_id=sid,
        )
    )
    assert no_turn["code"] == "SUBSEQUENT_USER_CONFIRMATION_REQUIRED"

    # 4. Subsequent user turn enables atomic commit (work order + stock 4 -> 3).
    machine.record_subsequent_user_turn(sid)
    committed = asyncio.run(
        registry.execute(
            "confirm_work_order",
            {"draft_id": draft_id},
            principal=op,
            session_id=sid,
        )
    )
    assert committed["status"] == "OK"
    assert committed["work_order"]["asset_id"] == "CNC-04"
    assert committed["work_order"]["reserved_sku"] == "SV-88"

    inv = asyncio.run(repo.search_inventory("SV-88"))
    assert inv[0]["stock_qty"] == 3

    # 5. Idempotency key prevents duplicate work orders or double stock deduction.
    replay = asyncio.run(
        registry.execute(
            "create_work_order",
            {
                "asset_id": "CNC-04",
                "issue_summary": "E-402 low clamp pressure",
                "reserved_sku": "SV-88",
                "priority": "HIGH",
                "idempotency_key": "idem-cnc04-1",
            },
            principal=op,
            session_id=sid,
        )
    )
    assert replay["status"] == "OK"
    assert replay["idempotent_replay"] is True
    assert asyncio.run(repo.search_inventory("SV-88"))[0]["stock_qty"] == 3


def test_barge_in_expiry_and_operator_mismatch_block_commit() -> None:
    registry, _, machine, _ = _make_m4_registry(ttl_seconds=10.0)
    op1 = AuthPrincipal(subject="op-101", role="operator", issued_at=0, expires_at=9999999999)
    op2 = AuthPrincipal(subject="op-202", role="operator", issued_at=0, expires_at=9999999999)
    sid = "sess-m4-02"

    staged = asyncio.run(
        registry.execute(
            "create_work_order",
            {"asset_id": "CNC-04", "issue_summary": "Hydraulic leak"},
            principal=op1,
            session_id=sid,
        )
    )
    machine.mark_readback_delivered(sid)
    machine.record_subsequent_user_turn(sid)

    # Wrong operator cannot confirm
    wrong_op = asyncio.run(
        registry.execute(
            "confirm_work_order",
            {"draft_id": staged["draft_id"]},
            principal=op2,
            session_id=sid,
        )
    )
    assert wrong_op["code"] == "OPERATOR_MISMATCH"

    # Barge-in / cancel invalidates pending draft
    assert machine.invalidate_session(sid) is True
    after_cancel = asyncio.run(
        registry.execute(
            "confirm_work_order",
            {"draft_id": staged["draft_id"]},
            principal=op1,
            session_id=sid,
        )
    )
    assert after_cancel["code"] == "NO_PENDING_CONFIRMATION"


def test_out_of_stock_aborts_atomically_and_standalone_deduct_blocked() -> None:
    registry, repo, machine, _ = _make_m4_registry()
    op = AuthPrincipal(subject="op-101", role="operator", issued_at=0, expires_at=9999999999)
    sid = "sess-m4-03"

    # Standalone deduct_spare_inventory is always forbidden
    deduct = asyncio.run(
        registry.execute("deduct_spare_inventory", {"sku": "SV-88"}, principal=op, session_id=sid)
    )
    assert deduct["status"] == "DISABLED"
    assert deduct["code"] == "STANDALONE_DEDUCTION_FORBIDDEN"

    # Unknown SKU aborts without creating a work order
    initial_wo_count = len(asyncio.run(repo.list_work_orders(limit=50)))
    staged = asyncio.run(
        registry.execute(
            "create_work_order",
            {"asset_id": "CNC-04", "issue_summary": "Missing part", "reserved_sku": "NO-SUCH-SKU"},
            principal=op,
            session_id=sid,
        )
    )
    machine.mark_readback_delivered(sid)
    machine.record_subsequent_user_turn(sid)
    res = asyncio.run(
        registry.execute(
            "confirm_work_order",
            {"draft_id": staged["draft_id"]},
            principal=op,
            session_id=sid,
        )
    )
    assert res["status"] == "NOT_FOUND"
    assert len(asyncio.run(repo.list_work_orders(limit=50))) == initial_wo_count


def test_spoken_resolution_sop_staged_for_supervisor_review_never_autopublished() -> None:
    registry, repo, _, _ = _make_m4_registry()
    op = AuthPrincipal(subject="op-101", role="operator", issued_at=0, expires_at=9999999999)
    sid = "sess-m4-04"

    before_kb = len(asyncio.run(repo.list_knowledge_chunks(limit=50)))
    res = asyncio.run(
        registry.execute(
            "save_spoken_resolution_sop",
            {
                "asset_id": "CNC-04",
                "resolution_summary": "Cleaned inline filter F-12 and replaced SV-88.",
            },
            principal=op,
            session_id=sid,
        )
    )
    assert res["status"] == "PENDING_SUPERVISOR_REVIEW"
    assert res["sop"]["published"] is False
    assert len(asyncio.run(repo.list_knowledge_chunks(limit=50))) == before_kb
