"""Synthetic local test fixtures for VaniOps (Milestone M2).

All records are explicitly marked ``synthetic: True`` and
``fixture_source: "m2_local_synthetic"`` so they are never confused with
production plant manuals, inventory, or work orders.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

SYNTHETIC_KNOWLEDGE_CHUNKS: list[dict[str, Any]] = [
    {
        "id": "syn-kb-001",
        "source_doc": "SYNTHETIC_CNC_04_Hydraulic_Manual_v1.pdf",
        "section_ref": "Section 4.2 - Fault E-402 Low Clamp Pressure",
        "page_ref": "p. 14",
        "language": "en",
        "content_en": (
            "CNC-04 Fault E-402 (Low Hydraulic Clamp Pressure): Inspect proportional solenoid valve SV-88 "
            "for coil continuity (24V DC) and check inline filter F-12 for blockage before resetting. "
            "Past incident INC-881 resolved by replacing SV-88 from Bay B-12."
        ),
        "keywords": ["cnc-04", "e-402", "hydraulic", "clamp", "pressure", "sv-88", "solenoid", "valve", "f-12", "filter", "inc-881", "b-12", "siemens"],
        "synthetic": True,
        "fixture_source": "m2_local_synthetic",
    },
    {
        "id": "syn-kb-002",
        "source_doc": "SYNTHETIC_Conveyor_Drive_SOP.pdf",
        "section_ref": "Section 2.1 - VFD Overcurrent Trip",
        "page_ref": "p. 7",
        "language": "en",
        "content_en": (
            "Alarm OC-11 on Conveyor Line 3 VFD indicates motor overload or seized idler bearing. "
            "Verify shaft rotation manually under LOTO before replacing drive fuse FU-30A."
        ),
        "keywords": ["oc-11", "conveyor", "line", "vfd", "motor", "overload", "bearing", "loto", "fu-30a", "fuse"],
        "synthetic": True,
        "fixture_source": "m2_local_synthetic",
    },
    {
        "id": "syn-kb-003",
        "source_doc": "SYNTHETIC_Pneumatic_Actuator_Guide.pdf",
        "section_ref": "Section 6.4 - Air Leak Diagnostics",
        "page_ref": "p. 22",
        "language": "en",
        "content_en": (
            "Slow cylinder return on Press-02 usually indicates worn rod seal RS-19 or "
            "exhaust muffler clogging at manifold M-04."
        ),
        "keywords": ["press-02", "cylinder", "pneumatic", "actuator", "leak", "rs-19", "seal", "m-04", "manifold"],
        "synthetic": True,
        "fixture_source": "m2_local_synthetic",
    },
]

SYNTHETIC_SPARE_INVENTORY: list[dict[str, Any]] = [
    {
        "sku": "SV-88",
        "part_name": "24V DC Hydraulic Solenoid Valve",
        "stock_qty": 4,
        "bay_location": "Bay B-12",
        "keywords": ["sv-88", "24v", "hydraulic", "solenoid", "valve"],
        "synthetic": True,
        "fixture_source": "m2_local_synthetic",
    },
    {
        "sku": "FU-30A",
        "part_name": "30A Fast-Acting VFD Fuse",
        "stock_qty": 12,
        "bay_location": "Bay B-14",
        "keywords": ["fu-30a", "30a", "fast-acting", "vfd", "fuse"],
        "synthetic": True,
        "fixture_source": "m2_local_synthetic",
    },
    {
        "sku": "RS-19",
        "part_name": "Pneumatic Cylinder Rod Seal Kit",
        "stock_qty": 2,
        "bay_location": "Bay C-03",
        "keywords": ["rs-19", "pneumatic", "cylinder", "rod", "seal", "kit"],
        "synthetic": True,
        "fixture_source": "m2_local_synthetic",
    },
]

SYNTHETIC_WORK_ORDERS: list[dict[str, Any]] = [
    {
        "wo_id": "INC-881",
        "asset_id": "CNC-04",
        "issue_summary": "Synthetic sample: E-402 intermittent clamp pressure drop",
        "reserved_sku": "SV-88",
        "priority": "HIGH",
        "status": "CLOSED_SYNTHETIC",
        "created_at": "2026-12-01T08:00:00+00:00",
        "synthetic": True,
        "fixture_source": "m2_local_synthetic",
    },
]


def load_synthetic_fixtures() -> dict[str, list[dict[str, Any]]]:
    """Return deep copies of synthetic fixtures so tests remain isolated."""
    return {
        "knowledge_chunks": deepcopy(SYNTHETIC_KNOWLEDGE_CHUNKS),
        "spare_inventory": deepcopy(SYNTHETIC_SPARE_INVENTORY),
        "work_orders": deepcopy(SYNTHETIC_WORK_ORDERS),
    }
