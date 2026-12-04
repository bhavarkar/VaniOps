# VaniOps Work-Order Safety Contract

## 1. M1 Enforcement (Implemented & Tested)

In Milestone M1, **all enterprise write operations are disabled**:
- `create_work_order`, `save_spoken_resolution_sop`, and `deduct_spare_inventory` are excluded from `GEMINI_ACTIVE_TOOL_DECLARATIONS`.
- Direct invocation via `EnterpriseToolRegistry.execute(...)` returns `{"status": "DISABLED", "code": "WRITE_OPERATIONS_DISABLED_M1"}` and emits a `tool_blocked` audit event.
- Model-supplied `confirmed_by_user=true` is **never** treated as authorization.
- No machine or PLC control operations are permitted in any milestone.

## 2. Future Work-Order Workflow Contract (M4 — Not Yet Implemented)

Before enabling work-order creation or inventory deduction in M4, the backend must implement a server-side confirmation state machine requiring:
1. **Authenticated Operator:** Verified principal with `operator` or `supervisor` role.
2. **Validated & Immutable Pending Payload:** Server-stored draft (`asset_id`, `issue_summary`, `reserved_sku`, `priority`) hashed/frozen before read-back.
3. **Completed Spoken Read-Back:** Audio/transcript read-back delivered to the operator.
4. **Explicit Subsequent User Confirmation:** A fresh user confirmation turn *after* read-back completion (never a single-turn model boolean).
5. **Session Binding & Expiry:** Pending confirmation bound to `session_id` and `operator_id` with a short TTL (e.g., 30–60s).
6. **Cancellation & Interruption Handling:** Barge-in or `cancel` invalidates any pending confirmation.
7. **Idempotency:** Client/session idempotency key preventing duplicate work orders on retry.
8. **Atomic Firestore Transactions:** Work-order creation and spare-inventory stock decrement executed inside a single Firestore `transaction`.
9. **Audit Record:** Immutable audit entry linking operator, session, confirmation timestamp, and resulting work-order ID.
10. **Supervisor-Reviewed SOPs:** Technician-reported resolutions saved as `PENDING_SUPERVISOR_REVIEW`, never auto-published as verified knowledge.
