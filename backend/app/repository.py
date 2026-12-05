"""Database repository interfaces for VaniOps (Milestone M3).

Replaces module-import-time ``firestore.Client()`` initialization with an
injectable async repository interface. Offline mode uses
``InMemoryEnterpriseRepository`` populated with synthetic fixtures;
``FirestoreEnterpriseRepository`` uses bounded indexed queries against
``vaniops-hackathon`` ``(default)`` when explicitly enabled.
"""

from __future__ import annotations

import asyncio
import re
import secrets
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from app.config import (
    AUTHORIZED_GCP_PROJECT_ID,
    ConfigurationError,
    Settings,
    load_isolated_adc_credentials,
    validate_credential_quota_project,
)
from app.fixtures import load_synthetic_fixtures

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\-_]{1,31}")


def extract_search_tokens(text: str, *, max_tokens: int = 10) -> list[str]:
    """Extract deduplicated lowercase search tokens (bounded for Firestore ``array_contains_any``)."""
    raw_tokens = _TOKEN_RE.findall(text.lower())
    seen: set[str] = set()
    ordered: list[str] = []
    for tok in raw_tokens:
        if len(tok) <= 2:
            continue
        if tok not in seen:
            seen.add(tok)
            ordered.append(tok)
            if len(ordered) >= max_tokens:
                break
    return ordered


def _score_knowledge_row(row: dict[str, Any], keywords: list[str]) -> int:
    haystack = (
        f"{row.get('source_doc', '')} "
        f"{row.get('section_ref', '')} "
        f"{row.get('content_en', '')} "
        f"{' '.join(str(k) for k in row.get('keywords', []))}"
    ).lower()
    return sum(1 for kw in keywords if kw in haystack)


class EnterpriseRepository(Protocol):
    """Abstract repository interface for enterprise read operations."""

    async def list_knowledge_chunks(self, limit: int = 15) -> list[dict[str, Any]]:
        ...

    async def list_spare_inventory(self, limit: int = 15) -> list[dict[str, Any]]:
        ...

    async def list_work_orders(self, limit: int = 15) -> list[dict[str, Any]]:
        ...

    async def search_knowledge(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        ...

    async def search_inventory(self, sku_or_part: str, limit: int = 5) -> list[dict[str, Any]]:
        ...

    async def create_work_order_atomic(
        self,
        *,
        asset_id: str,
        issue_summary: str,
        reserved_sku: str | None,
        priority: str,
        operator_id: str,
        session_id: str,
        payload_hash: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        ...

    async def save_pending_sop(
        self,
        *,
        asset_id: str,
        resolution_summary: str,
        operator_id: str,
        session_id: str,
    ) -> dict[str, Any]:
        ...


class InMemoryEnterpriseRepository:
    """Thread/async-safe in-memory repository backed by synthetic local fixtures."""

    def __init__(self, fixtures: dict[str, list[dict[str, Any]]] | None = None) -> None:
        data = fixtures if fixtures is not None else load_synthetic_fixtures()
        self._knowledge: list[dict[str, Any]] = deepcopy(data.get("knowledge_chunks", []))
        self._inventory: list[dict[str, Any]] = deepcopy(data.get("spare_inventory", []))
        self._work_orders: list[dict[str, Any]] = deepcopy(data.get("work_orders", []))
        self._pending_sops: list[dict[str, Any]] = []
        self._write_lock = asyncio.Lock()

    async def list_knowledge_chunks(self, limit: int = 15) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 50))
        return deepcopy(self._knowledge[:bounded])

    async def list_spare_inventory(self, limit: int = 15) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 50))
        return deepcopy(self._inventory[:bounded])

    async def list_work_orders(self, limit: int = 15) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 50))
        ordered = sorted(self._work_orders, key=lambda x: x.get("created_at", ""), reverse=True)
        return deepcopy(ordered[:bounded])

    async def search_knowledge(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 10))
        keywords = extract_search_tokens(query, max_tokens=10)
        if not keywords:
            return []

        scored: list[tuple[int, dict[str, Any]]] = []
        for row in self._knowledge:
            score = _score_knowledge_row(row, keywords)
            if score > 0:
                scored.append((score, row))

        scored.sort(key=lambda item: item[0], reverse=True)
        return deepcopy([row for _, row in scored[:bounded]])

    async def search_inventory(self, sku_or_part: str, limit: int = 5) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 10))
        term = sku_or_part.strip().lower()
        if not term:
            return []

        tokens = extract_search_tokens(term, max_tokens=10)
        matches: list[dict[str, Any]] = []
        for row in self._inventory:
            sku_val = str(row.get("sku", "")).lower()
            part_val = str(row.get("part_name", "")).lower()
            if term in sku_val or term in part_val or any(tok in part_val or tok in sku_val for tok in tokens):
                matches.append(row)

        return deepcopy(matches[:bounded])

    async def create_work_order_atomic(
        self,
        *,
        asset_id: str,
        issue_summary: str,
        reserved_sku: str | None,
        priority: str,
        operator_id: str,
        session_id: str,
        payload_hash: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        async with self._write_lock:
            for existing in self._work_orders:
                if existing.get("idempotency_key") == idempotency_key:
                    return {"status": "OK", "idempotent_replay": True, "work_order": deepcopy(existing)}

            sku_clean = reserved_sku.strip() if reserved_sku else None
            reserved_row: dict[str, Any] | None = None
            if sku_clean:
                for row in self._inventory:
                    if str(row.get("sku", "")).lower() == sku_clean.lower():
                        reserved_row = row
                        break
                if reserved_row is None:
                    return {
                        "status": "NOT_FOUND",
                        "retryable": False,
                        "message": f"Spare SKU {sku_clean!r} not found; work order aborted.",
                    }
                if int(reserved_row.get("stock_qty", 0)) < 1:
                    return {
                        "status": "OUT_OF_STOCK",
                        "retryable": False,
                        "message": f"Spare SKU {sku_clean!r} has 0 stock; work order aborted.",
                    }
                reserved_row["stock_qty"] = int(reserved_row["stock_qty"]) - 1

            wo_id = f"WO-{secrets.token_hex(3).upper()}"
            work_order = {
                "wo_id": wo_id,
                "asset_id": asset_id,
                "issue_summary": issue_summary,
                "reserved_sku": sku_clean,
                "priority": priority,
                "status": "OPEN",
                "operator_id": operator_id,
                "session_id": session_id,
                "payload_hash": payload_hash,
                "idempotency_key": idempotency_key,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "synthetic": True,
            }
            self._work_orders.append(work_order)
            return {"status": "OK", "idempotent_replay": False, "work_order": deepcopy(work_order)}

    async def save_pending_sop(
        self,
        *,
        asset_id: str,
        resolution_summary: str,
        operator_id: str,
        session_id: str,
    ) -> dict[str, Any]:
        async with self._write_lock:
            sop_id = f"SOP-PEND-{secrets.token_hex(3).upper()}"
            entry = {
                "sop_id": sop_id,
                "asset_id": asset_id,
                "resolution_summary": resolution_summary,
                "operator_id": operator_id,
                "session_id": session_id,
                "status": "PENDING_SUPERVISOR_REVIEW",
                "published": False,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "synthetic": True,
            }
            self._pending_sops.append(entry)
            return deepcopy(entry)


class FirestoreEnterpriseRepository:
    """Async Cloud Firestore adapter using bounded indexed queries (M3)."""

    def __init__(
        self,
        settings: Settings,
        *,
        client_factory: Callable[[], Any] | None = None,
        credentials_loader: Callable[[], tuple[object, str]] | None = None,
    ) -> None:
        if settings.offline_mode or not settings.enable_cloud_firestore:
            raise ConfigurationError(
                "Cloud Firestore repository is disabled in offline mode."
            )
        if settings.gcp_project_id != AUTHORIZED_GCP_PROJECT_ID:
            raise ConfigurationError(
                f"Refusing Firestore initialization for unauthorized project {settings.gcp_project_id!r}."
            )
        if settings.firestore_database != "(default)":
            raise ConfigurationError(
                f"Refusing Firestore initialization for unauthorized database {settings.firestore_database!r}."
            )
        self._settings = settings
        self._client_factory = client_factory
        self._credentials_loader = credentials_loader
        self._client: Any | None = None

    def _resolve_credentials(self) -> object:
        if self._credentials_loader is not None:
            creds, project = self._credentials_loader()
            if project != AUTHORIZED_GCP_PROJECT_ID:
                raise ConfigurationError(
                    f"Credential project {project!r} does not match {AUTHORIZED_GCP_PROJECT_ID!r}."
                )
            return creds
        if self._settings.deployment_mode == "local":
            creds, _ = load_isolated_adc_credentials()
            return creds
        import google.auth

        creds, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/datastore"]
        )
        validate_credential_quota_project(creds, allow_cloud_service_account=True)
        return creds

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if self._client_factory is not None:
            self._client = self._client_factory()
            return self._client

        from google.cloud import firestore

        creds = self._resolve_credentials()
        self._client = firestore.AsyncClient(
            project=AUTHORIZED_GCP_PROJECT_ID,
            credentials=creds,
            database=self._settings.firestore_database,
        )
        return self._client

    @staticmethod
    def _doc_to_dict(snap: Any) -> dict[str, Any]:
        data = dict(snap.to_dict() or {})
        if "id" not in data and hasattr(snap, "id"):
            data["id"] = snap.id
        return data

    async def _collect_stream(self, query_obj: Any) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        async for snap in query_obj.stream():
            results.append(self._doc_to_dict(snap))
        return results

    async def list_knowledge_chunks(self, limit: int = 15) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 50))
        client = self._get_client()
        query_obj = client.collection("knowledge_chunks").limit(bounded)
        return await self._collect_stream(query_obj)

    async def list_spare_inventory(self, limit: int = 15) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 50))
        client = self._get_client()
        query_obj = client.collection("spare_inventory").limit(bounded)
        return await self._collect_stream(query_obj)

    async def list_work_orders(self, limit: int = 15) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 50))
        client = self._get_client()
        query_obj = (
            client.collection("work_orders")
            .order_by("created_at", direction="DESCENDING")
            .limit(bounded)
        )
        return await self._collect_stream(query_obj)

    async def search_knowledge(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 10))
        keywords = extract_search_tokens(query, max_tokens=10)
        if not keywords:
            return []

        from google.cloud.firestore_v1.base_query import FieldFilter

        client = self._get_client()
        fetch_limit = min(bounded * 4, 25)
        query_obj = (
            client.collection("knowledge_chunks")
            .where(filter=FieldFilter("keywords", "array_contains_any", keywords))
            .limit(fetch_limit)
        )
        candidates = await self._collect_stream(query_obj)
        if not candidates:
            return []

        scored: list[tuple[int, dict[str, Any]]] = []
        for row in candidates:
            score = _score_knowledge_row(row, keywords)
            if score > 0:
                scored.append((score, row))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [row for _, row in scored[:bounded]]

    async def search_inventory(self, sku_or_part: str, limit: int = 5) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 10))
        term = sku_or_part.strip().lower()
        if not term:
            return []
        tokens = extract_search_tokens(term, max_tokens=10)
        if not tokens:
            return []

        from google.cloud.firestore_v1.base_query import FieldFilter

        client = self._get_client()
        fetch_limit = min(bounded * 4, 25)
        query_obj = (
            client.collection("spare_inventory")
            .where(filter=FieldFilter("keywords", "array_contains_any", tokens))
            .limit(fetch_limit)
        )
        candidates = await self._collect_stream(query_obj)
        matches: list[dict[str, Any]] = []
        for row in candidates:
            sku_val = str(row.get("sku", "")).lower()
            part_val = str(row.get("part_name", "")).lower()
            if term in sku_val or term in part_val or any(tok in part_val or tok in sku_val for tok in tokens):
                matches.append(row)
        return matches[:bounded]

    async def create_work_order_atomic(
        self,
        *,
        asset_id: str,
        issue_summary: str,
        reserved_sku: str | None,
        priority: str,
        operator_id: str,
        session_id: str,
        payload_hash: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        from google.cloud import firestore

        client = self._get_client()
        sku_clean = reserved_sku.strip() if reserved_sku else None
        wo_id = f"WO-{secrets.token_hex(3).upper()}"
        wo_ref = client.collection("work_orders").document(wo_id)
        idem_ref = client.collection("work_order_idempotency").document(
            idempotency_key.replace("/", "_")
        )

        @firestore.async_transactional
        async def _txn_create(transaction: Any) -> dict[str, Any]:
            idem_snap = await idem_ref.get(transaction=transaction)
            if idem_snap.exists:
                existing_data = dict(idem_snap.to_dict() or {})
                return {
                    "status": "OK",
                    "idempotent_replay": True,
                    "work_order": existing_data.get("work_order", {}),
                }

            if sku_clean:
                inv_ref = client.collection("spare_inventory").document(sku_clean)
                inv_snap = await inv_ref.get(transaction=transaction)
                if not inv_snap.exists:
                    return {
                        "status": "NOT_FOUND",
                        "retryable": False,
                        "message": f"Spare SKU {sku_clean!r} not found; work order aborted.",
                    }
                inv_data = dict(inv_snap.to_dict() or {})
                qty = int(inv_data.get("stock_qty", 0))
                if qty < 1:
                    return {
                        "status": "OUT_OF_STOCK",
                        "retryable": False,
                        "message": f"Spare SKU {sku_clean!r} has 0 stock; work order aborted.",
                    }
                transaction.update(inv_ref, {"stock_qty": qty - 1})

            work_order = {
                "wo_id": wo_id,
                "asset_id": asset_id,
                "issue_summary": issue_summary,
                "reserved_sku": sku_clean,
                "priority": priority,
                "status": "OPEN",
                "operator_id": operator_id,
                "session_id": session_id,
                "payload_hash": payload_hash,
                "idempotency_key": idempotency_key,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            transaction.set(wo_ref, work_order)
            transaction.set(idem_ref, {"wo_id": wo_id, "work_order": work_order})
            return {"status": "OK", "idempotent_replay": False, "work_order": work_order}

        transaction = client.transaction()
        return await _txn_create(transaction)

    async def save_pending_sop(
        self,
        *,
        asset_id: str,
        resolution_summary: str,
        operator_id: str,
        session_id: str,
    ) -> dict[str, Any]:
        client = self._get_client()
        sop_id = f"SOP-PEND-{secrets.token_hex(3).upper()}"
        entry = {
            "sop_id": sop_id,
            "asset_id": asset_id,
            "resolution_summary": resolution_summary,
            "operator_id": operator_id,
            "session_id": session_id,
            "status": "PENDING_SUPERVISOR_REVIEW",
            "published": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await client.collection("pending_sops").document(sop_id).set(entry)
        return entry
