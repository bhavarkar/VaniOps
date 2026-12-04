"""Database repository interfaces for VaniOps (Milestone M1).

Replaces module-import-time ``firestore.Client()`` initialization with an
injectable repository interface. Offline mode uses ``InMemoryEnterpriseRepository``
populated with synthetic fixtures; cloud Firestore remains disabled in M1.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Protocol

from app.config import AUTHORIZED_GCP_PROJECT_ID, ConfigurationError, Settings
from app.fixtures import load_synthetic_fixtures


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


class InMemoryEnterpriseRepository:
    """Thread/async-safe in-memory repository backed by synthetic local fixtures."""

    def __init__(self, fixtures: dict[str, list[dict[str, Any]]] | None = None) -> None:
        data = fixtures if fixtures is not None else load_synthetic_fixtures()
        self._knowledge: list[dict[str, Any]] = deepcopy(data.get("knowledge_chunks", []))
        self._inventory: list[dict[str, Any]] = deepcopy(data.get("spare_inventory", []))
        self._work_orders: list[dict[str, Any]] = deepcopy(data.get("work_orders", []))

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
        keywords = [w.strip(".,?!:;()[]\"'").lower() for w in query.split() if len(w.strip(".,?!:;()[]\"'")) > 2]
        if not keywords:
            return []

        scored: list[tuple[int, dict[str, Any]]] = []
        for row in self._knowledge:
            haystack = (
                f"{row.get('source_doc', '')} "
                f"{row.get('section_ref', '')} "
                f"{row.get('content_en', '')}"
            ).lower()
            score = sum(1 for kw in keywords if kw in haystack)
            if score > 0:
                scored.append((score, row))

        scored.sort(key=lambda item: item[0], reverse=True)
        return deepcopy([row for _, row in scored[:bounded]])

    async def search_inventory(self, sku_or_part: str, limit: int = 5) -> list[dict[str, Any]]:
        bounded = max(1, min(limit, 10))
        term = sku_or_part.strip().lower()
        if not term:
            return []

        tokens = [tok for tok in term.split() if len(tok) > 2]
        matches: list[dict[str, Any]] = []
        for row in self._inventory:
            sku_val = str(row.get("sku", "")).lower()
            part_val = str(row.get("part_name", "")).lower()
            if term in sku_val or term in part_val or any(tok in part_val or tok in sku_val for tok in tokens):
                matches.append(row)

        return deepcopy(matches[:bounded])


class FirestoreEnterpriseRepository:
    """Placeholder Firestore adapter that refuses initialization in offline/M1 mode."""

    def __init__(self, settings: Settings) -> None:
        if settings.offline_mode or not settings.enable_cloud_firestore:
            raise ConfigurationError(
                "Cloud Firestore repository is disabled in offline/M1 mode."
            )
        if settings.gcp_project_id != AUTHORIZED_GCP_PROJECT_ID:
            raise ConfigurationError(
                f"Refusing Firestore initialization for unauthorized project {settings.gcp_project_id!r}."
            )
        raise NotImplementedError(
            "Cloud Firestore runtime wiring is deferred to M2+ after cloud auth & quota validation."
        )
