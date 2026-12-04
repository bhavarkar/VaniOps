# VaniOps Architecture (Milestone M1)

## 1. Module Structure

The backend is refactored under `backend/app/` while preserving `main:app` in `backend/main.py` for Docker and Uvicorn compatibility:

- `backend/main.py`: Thin ASGI entry point (`app = create_app()`). Importing this module creates **no** Google Cloud clients and makes **no** network calls.
- `backend/app/factory.py`: Dependency-injected `create_app(...)` factory, CORS configuration, and global sanitized exception handler.
- `backend/app/config.py`: Centralized, immutable `Settings` and strict `vaniops-hackathon` project isolation.
- `backend/app/auth.py`: Local prototype HMAC-SHA256 bearer token service, RBAC (`operator`, `supervisor`), and origin validation.
- `backend/app/routes.py`: HTTP (`/health`, `/state`, `/auth/dev-token` in offline dev mode only) and WebSocket (`/ws/live`) handlers.
- `backend/app/ws_session.py`: WebSocket session manager, concurrency/duration limits, frame/audio validation, and lifecycle cleanup.
- `backend/app/voice_provider.py`: `VoiceProvider` protocol, `OfflineMockVoiceProvider` (active in M1), and `DisabledVertexLiveProvider` (refuses live calls in M1).
- `backend/app/tools.py`: `EnterpriseToolRegistry` exposing only read-only lookup tools in `GEMINI_ACTIVE_TOOL_DECLARATIONS` and blocking all write tools.
- `backend/app/repository.py`: `EnterpriseRepository` protocol, `InMemoryEnterpriseRepository` (active in M1), and `FirestoreEnterpriseRepository` stub (disabled in M1).
- `backend/app/fixtures.py`: Synthetic local test fixtures explicitly tagged with `synthetic: True` and `fixture_source: "m1_local_synthetic"`.
- `backend/app/audit.py`: Structured JSON audit & telemetry logger with secret redaction.
- `backend/tools.py`: Backwards-compatible shim without import-time Firestore initialization.

## 2. Implementation Status Matrix

| Component | Status in M1 | Notes |
| --- | --- | --- |
| Configuration & Project Isolation | **Implemented & Tested** | Enforces `vaniops-hackathon` only; offline mode default `true`. |
| Prototype Auth & RBAC | **Implemented & Tested** | HMAC-SHA256 bearer tokens in offline dev mode; fails closed in cloud mode. |
| Read-Only Knowledge & Inventory Tools | **Implemented & Tested** | Bounded results, explicit `NOT_FOUND`, citation metadata preserved. |
| Write Tool Blocking | **Implemented & Tested** | `create_work_order`, `save_spoken_resolution_sop`, `deduct_spare_inventory` disabled. |
| WebSocket Session & Cost Guards | **Implemented & Tested** | 180s max duration, 2 global / 1 per-operator, 64 KiB frame, 16 KiB audio. |
| Voice Provider | **Mocked** | `OfflineMockVoiceProvider` in M1; `DisabledVertexLiveProvider` blocks live calls. |
| Enterprise Repository | **Mocked (In-Memory)** | `InMemoryEnterpriseRepository` with synthetic fixtures; Firestore disabled. |
| Vertex AI Gemini Live Integration | **Future (M2+)** | Deferred until M1 handover and owner approval. |
| Work-Order Confirmation State Machine | **Future (M4)** | Documented in `WORK_ORDER_SAFETY_CONTRACT.md`; disabled in M1. |

## 3. Known Limitations & Unresolved Owner Decisions

- **Known Limitations:** No persistent storage across restarts in offline mode; no real audio transcription or Gemini Live streaming in M1; local session limits do not enforce global GCP billing caps.
- **Unresolved Owner Decisions:**
  1. Production authentication provider choice (Firebase Auth vs. Identity Platform vs. IAP).
  2. Verification of Gemini Live model availability (`gemini-2.5-flash-native-audio-preview-12-2025` vs. `Gemini 3.8 Live` candidate).
  3. Production Firestore security rules and composite index rollout schedule (M2+).
