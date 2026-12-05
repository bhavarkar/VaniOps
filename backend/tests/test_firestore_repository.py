"""Offline unit tests for Milestone M3 Firestore repository and seeding guards."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.config import (
    AUTHORIZED_GCP_PROJECT_ID,
    AUTHORIZED_GCP_PROJECT_NUMBER,
    ConfigurationError,
    Settings,
    validate_credential_quota_project,
)
from app.fixtures import load_synthetic_fixtures
from app.repository import FirestoreEnterpriseRepository, extract_search_tokens
from scripts.seed_firestore_demo import main as seed_main, seed_firestore_demo


class _FakeSnap:
    def __init__(self, doc_id: str, data: dict) -> None:
        self.id = doc_id
        self._data = data

    def to_dict(self) -> dict:
        return dict(self._data)


class _FakeQuery:
    def __init__(self, docs: list[_FakeSnap], *, max_limit: int | None = None) -> None:
        self._docs = docs
        self._limit = max_limit
        self._where_filters: list[tuple[str, str, object]] = []
        self._ordered_desc = False

    def where(self, *, filter=None, field_path: str | None = None, op_string: str | None = None, value: object = None):  # noqa: A002
        if filter is not None:
            self._where_filters.append((filter.field_path, filter.op_string, filter.value))
        elif field_path is not None and op_string is not None:
            self._where_filters.append((field_path, op_string, value))
        return self

    def order_by(self, field_path: str, direction: str = "ASCENDING"):
        if direction == "DESCENDING":
            self._ordered_desc = True
        return self

    def limit(self, count: int):
        self._limit = count
        return self

    async def stream(self):
        rows = list(self._docs)
        for field_path, op_string, val in self._where_filters:
            if op_string == "array_contains_any" and isinstance(val, list):
                wanted = set(val)
                rows = [
                    snap
                    for snap in rows
                    if wanted & set(snap.to_dict().get(field_path, []))
                ]
        if self._ordered_desc:
            rows.sort(key=lambda s: s.to_dict().get("created_at", ""), reverse=True)
        if self._limit is not None:
            rows = rows[: self._limit]
        for snap in rows:
            yield snap


class _FakeCollection:
    def __init__(self, docs: list[_FakeSnap]) -> None:
        self._docs = docs
        self.written: dict[str, dict] = {}

    def limit(self, count: int) -> _FakeQuery:
        return _FakeQuery(self._docs, max_limit=count)

    def order_by(self, field_path: str, direction: str = "ASCENDING") -> _FakeQuery:
        return _FakeQuery(self._docs).order_by(field_path, direction=direction)

    def where(self, *, filter=None) -> _FakeQuery:  # noqa: A002
        return _FakeQuery(self._docs).where(filter=filter)

    def document(self, doc_id: str):
        parent = self

        class _DocRef:
            def set(self, payload: dict) -> None:
                parent.written[doc_id] = dict(payload)

        return _DocRef()


class _FakeFirestoreClient:
    def __init__(self) -> None:
        fixtures = load_synthetic_fixtures()
        self.collections = {
            "knowledge_chunks": _FakeCollection(
                [_FakeSnap(str(r["id"]), r) for r in fixtures["knowledge_chunks"]]
            ),
            "spare_inventory": _FakeCollection(
                [_FakeSnap(str(r["sku"]), r) for r in fixtures["spare_inventory"]]
            ),
            "work_orders": _FakeCollection(
                [_FakeSnap(str(r["wo_id"]), r) for r in fixtures["work_orders"]]
            ),
        }

    def collection(self, name: str) -> _FakeCollection:
        return self.collections[name]


def _make_m3_settings(**overrides) -> Settings:
    defaults = {
        "offline_mode": False,
        "enable_cloud_firestore": True,
        "repository_mode": "firestore",
        "voice_provider_mode": "offline_mock",
        "allow_live_model_calls": False,
        "enable_live_gemini": False,
        "enable_write_tools": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_firestore_repo_refuses_offline_or_disabled() -> None:
    with pytest.raises(ConfigurationError, match="offline"):
        FirestoreEnterpriseRepository(Settings(offline_mode=True))
    with pytest.raises(ConfigurationError, match="offline"):
        FirestoreEnterpriseRepository(Settings(offline_mode=False, enable_cloud_firestore=False))
    with pytest.raises(ConfigurationError, match="enable_cloud_firestore"):
        _make_m3_settings(enable_cloud_firestore=False)


def test_firestore_repo_refuses_unauthorized_database_or_project() -> None:
    s = _make_m3_settings()
    bad_db = replace(s, firestore_database="other-db")
    with pytest.raises(ConfigurationError, match="unauthorized database"):
        FirestoreEnterpriseRepository(bad_db)


def test_firestore_repo_bounded_lists_and_search_with_mock_client() -> None:
    fake_client = _FakeFirestoreClient()
    repo = FirestoreEnterpriseRepository(
        _make_m3_settings(),
        client_factory=lambda: fake_client,
    )

    kb = asyncio.run(repo.list_knowledge_chunks(limit=2))
    inv = asyncio.run(repo.list_spare_inventory(limit=2))
    wo = asyncio.run(repo.list_work_orders(limit=5))
    assert len(kb) == 2
    assert len(inv) == 2
    assert len(wo) == 1

    # Matching query preserves citations
    hits = asyncio.run(repo.search_knowledge("CNC-04 E-402 hydraulic", limit=3))
    assert len(hits) == 1
    assert hits[0]["source_doc"] == "SYNTHETIC_CNC_04_Hydraulic_Manual_v1.pdf"
    assert hits[0]["page_ref"] == "p. 14"

    # Non-matching query returns empty list (no fallback)
    assert asyncio.run(repo.search_knowledge("quantum flux capacitor", limit=3)) == []

    # Matching inventory
    parts = asyncio.run(repo.search_inventory("SV-88", limit=5))
    assert len(parts) == 1
    assert parts[0]["bay_location"] == "Bay B-12"

    # Non-matching inventory returns empty list (no full inventory dump)
    assert asyncio.run(repo.search_inventory("NONEXISTENT-PART-999", limit=5)) == []


def test_validate_credential_quota_project_allows_cloud_run_sa_only_when_enabled() -> None:
    sa_creds = SimpleNamespace(
        quota_project_id=None,
        service_account_email=f"vaniops@{AUTHORIZED_GCP_PROJECT_ID}.iam.gserviceaccount.com",
    )
    with pytest.raises(ConfigurationError):
        validate_credential_quota_project(sa_creds, allow_cloud_service_account=False)
    validate_credential_quota_project(sa_creds, allow_cloud_service_account=True)

    compute_sa = SimpleNamespace(
        quota_project_id=None,
        service_account_email=f"{AUTHORIZED_GCP_PROJECT_NUMBER}-compute@developer.gserviceaccount.com",
    )
    validate_credential_quota_project(compute_sa, allow_cloud_service_account=True)

    wrong_sa = SimpleNamespace(
        quota_project_id=None,
        service_account_email="other@unrelated-project.iam.gserviceaccount.com",
    )
    with pytest.raises(ConfigurationError):
        validate_credential_quota_project(wrong_sa, allow_cloud_service_account=True)


def test_extract_search_tokens_is_bounded_and_deduplicated() -> None:
    tokens = extract_search_tokens("CNC-04 E-402 E-402 " + " ".join(f"tok{i}" for i in range(20)))
    assert len(tokens) == 10
    assert tokens[0] == "cnc-04"
    assert tokens[1] == "e-402"


def test_seed_firestore_demo_refuses_without_explicit_flag_and_writes_with_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    assert seed_main([]) == 2

    monkeypatch.setenv("VANIOPS_OFFLINE_MODE", "false")
    monkeypatch.setenv("VANIOPS_ENABLE_CLOUD_FIRESTORE", "true")
    monkeypatch.setenv("GCP_PROJECT_ID", AUTHORIZED_GCP_PROJECT_ID)

    fake_client = _FakeFirestoreClient()
    counts = seed_firestore_demo(
        credentials_loader=lambda: (object(), AUTHORIZED_GCP_PROJECT_ID),
        client_factory=lambda _creds: fake_client,
    )
    assert counts == {"knowledge_chunks": 3, "spare_inventory": 3, "work_orders": 1}
    assert "syn-kb-001" in fake_client.collections["knowledge_chunks"].written
    assert "SV-88" in fake_client.collections["spare_inventory"].written
    assert "INC-881" in fake_client.collections["work_orders"].written
