import os
import uuid
from datetime import datetime, timezone
from google.cloud import firestore

PROJECT_ID = os.environ.get("GCP_PROJECT_ID", "vaniops-hackathon")
db = firestore.Client(project=PROJECT_ID)


def search_enterprise_knowledge(query: str) -> dict:
    keywords = [w.strip(".,?!").lower() for w in query.split() if len(w) > 2]
    docs = [d.to_dict() for d in db.collection("knowledge_chunks").stream()]

    scored = []
    for r in docs:
        haystack = f"{r.get('source_doc', '')} {r.get('section_ref', '')} {r.get('content_en', '')}".lower()
        score = sum(1 for kw in keywords if kw in haystack)
        scored.append((score, r))

    scored.sort(key=lambda x: x[0], reverse=True)
    matches = [r for score, r in scored[:3] if score > 0] or docs[:2]
    return {"matches": matches}


def check_spare_inventory(sku_or_part: str) -> dict:
    term = sku_or_part.strip().lower()
    rows = [d.to_dict() for d in db.collection("spare_inventory").stream()]
    matches = [
        r for r in rows
        if term in str(r.get("sku", "")).lower()
        or term in str(r.get("part_name", "")).lower()
        or any(tok in str(r.get("part_name", "")).lower() for tok in term.split() if len(tok) > 3)
    ]
    return {"inventory": matches or rows}


def create_work_order(
    asset_id: str,
    issue_summary: str,
    reserved_sku: str,
    priority: str = "HIGH",
    confirmed_by_user: bool = False,
) -> dict:
    if not confirmed_by_user:
        return {
            "status": "PENDING_READBACK_CONFIRMATION",
            "message": (
                f"Do NOT save yet. Read back clearly in the user's language and ask for confirmation: "
                f"Asset={asset_id}, Issue={issue_summary}, Spare SKU={reserved_sku}, Priority={priority}."
            ),
        }

    wo_id = f"WO-{str(uuid.uuid4())[:4].upper()}"
    sku = reserved_sku.upper()
    inv_ref = db.collection("spare_inventory").document(sku)
    inv_snap = inv_ref.get()

    reserved_valid_sku = None
    if inv_snap.exists:
        reserved_valid_sku = sku
        qty = int(inv_snap.to_dict().get("stock_qty", 0))
        if qty > 0:
            inv_ref.update({"stock_qty": qty - 1})

    record = {
        "wo_id": wo_id,
        "asset_id": asset_id,
        "issue_summary": issue_summary,
        "reserved_sku": reserved_valid_sku,
        "priority": priority.upper(),
        "status": "DISPATCHED",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    db.collection("work_orders").document(wo_id).set(record)
    return {"status": "COMMITTED", "work_order": record}


def save_spoken_resolution_sop(wo_id: str, spoken_fix_summary: str) -> dict:
    entry = {
        "source_doc": f"Floor_Voice_Log_{wo_id}",
        "section_ref": f"Verified Fix ({wo_id})",
        "language": "en-hinglish",
        "content_en": f"Work Order {wo_id} resolution reported by technician: {spoken_fix_summary}",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    doc_id = f"fix-{wo_id}-{str(uuid.uuid4())[:4]}"
    db.collection("knowledge_chunks").document(doc_id).set(entry)
    return {"status": "INDEXED", "knowledge_entry": entry}


TOOL_DECLARATIONS = [
    {
        "name": "search_enterprise_knowledge",
        "description": "Search English OEM manuals, SOPs, and past incident tickets for troubleshooting steps.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING", "description": "Fault code, symptom, or equipment query"}
            },
            "required": ["query"],
        },
    },
    {
        "name": "check_spare_inventory",
        "description": "Check spare part availability and bay location by SKU or part name.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "sku_or_part": {"type": "STRING", "description": "SKU code or part name such as SV-88 or solenoid valve"}
            },
            "required": ["sku_or_part"],
        },
    },
    {
        "name": "create_work_order",
        "description": "Create a maintenance work order. Always pass confirmed_by_user=false first until the user verbally confirms the read-back.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "asset_id": {"type": "STRING"},
                "issue_summary": {"type": "STRING"},
                "reserved_sku": {"type": "STRING"},
                "priority": {"type": "STRING"},
                "confirmed_by_user": {"type": "BOOLEAN"},
            },
            "required": ["asset_id", "issue_summary", "reserved_sku", "confirmed_by_user"],
        },
    },
    {
        "name": "save_spoken_resolution_sop",
        "description": "Save a spoken fix summary after resolving an issue so future shop-floor queries can use it.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "wo_id": {"type": "STRING"},
                "spoken_fix_summary": {"type": "STRING"},
            },
            "required": ["wo_id", "spoken_fix_summary"],
        },
    },
]


def execute_tool(name: str, args: dict) -> dict:
    if name == "search_enterprise_knowledge":
        return search_enterprise_knowledge(**args)
    if name == "check_spare_inventory":
        return check_spare_inventory(**args)
    if name == "create_work_order":
        return create_work_order(**args)
    if name == "save_spoken_resolution_sop":
        return save_spoken_resolution_sop(**args)
    return {"error": f"Unknown tool: {name}"}
