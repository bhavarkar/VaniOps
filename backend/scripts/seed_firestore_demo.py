"""Manual, explicitly authorized Firestore seed script for VaniOps (Milestone M3).

Refuses to execute unless:
1. ``--authorize-firestore-seed`` CLI flag is passed.
2. ``VANIOPS_OFFLINE_MODE=false`` and ``VANIOPS_ENABLE_CLOUD_FIRESTORE=true``.
3. Resource project and isolated ADC quota project both equal ``vaniops-hackathon``.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import (
    AUTHORIZED_GCP_PROJECT_ID,
    ConfigurationError,
    load_isolated_adc_credentials,
    load_settings,
)
from app.fixtures import load_synthetic_fixtures


def seed_firestore_demo(
    *,
    credentials_loader: Callable[[], tuple[object, str]] | None = None,
    client_factory: Callable[[object], object] | None = None,
) -> dict[str, int]:
    settings = load_settings()
    if settings.gcp_project_id != AUTHORIZED_GCP_PROJECT_ID:
        raise ConfigurationError("Unauthorized GCP project.")
    if settings.offline_mode or not settings.enable_cloud_firestore:
        raise ConfigurationError(
            "Firestore seeding requires VANIOPS_OFFLINE_MODE=false and VANIOPS_ENABLE_CLOUD_FIRESTORE=true."
        )

    loader = credentials_loader or load_isolated_adc_credentials
    creds, _ = loader()

    if client_factory is not None:
        client = client_factory(creds)
    else:
        from google.cloud import firestore

        client = firestore.Client(
            project=AUTHORIZED_GCP_PROJECT_ID,
            credentials=creds,
            database=settings.firestore_database,
        )

    fixtures = load_synthetic_fixtures()
    counts = {"knowledge_chunks": 0, "spare_inventory": 0, "work_orders": 0}

    for row in fixtures["knowledge_chunks"]:
        doc_id = str(row["id"])
        client.collection("knowledge_chunks").document(doc_id).set(row)
        counts["knowledge_chunks"] += 1

    for row in fixtures["spare_inventory"]:
        doc_id = str(row["sku"])
        client.collection("spare_inventory").document(doc_id).set(row)
        counts["spare_inventory"] += 1

    for row in fixtures["work_orders"]:
        doc_id = str(row["wo_id"])
        client.collection("work_orders").document(doc_id).set(row)
        counts["work_orders"] += 1

    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed VaniOps Firestore (default) with demo fixtures.")
    parser.add_argument(
        "--authorize-firestore-seed",
        action="store_true",
        help="Explicitly authorize writing demo documents to vaniops-hackathon Firestore.",
    )
    args = parser.parse_args(argv)
    if not args.authorize_firestore_seed:
        print("REFUSED: Pass --authorize-firestore-seed to permit Firestore writes.", file=sys.stderr)
        return 2
    if os.environ.get("VANIOPS_OFFLINE_MODE", "true").lower() != "false":
        print("REFUSED: VANIOPS_OFFLINE_MODE=false is required.", file=sys.stderr)
        return 2
    if os.environ.get("VANIOPS_ENABLE_CLOUD_FIRESTORE", "false").lower() != "true":
        print("REFUSED: VANIOPS_ENABLE_CLOUD_FIRESTORE=true is required.", file=sys.stderr)
        return 2

    counts = seed_firestore_demo()
    print(f"Seeded Firestore (vaniops-hackathon): {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
