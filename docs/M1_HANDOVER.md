# VaniOps — Milestone M1 & M1.9 Handover Report

- **M1 / M1.9 Status:** `PASS`
- **Starting Git Commit:** `6297144` (`main`, clean working tree, no remote repositories)
- **Cloud / Gemini Calls Performed:** `0` (Offline mode only; zero GCP resources modified, zero Gemini API calls, zero production Firestore access)
- **Recovery Archive Integrity:** `_recovery_20261204_230500/` untouched (3 original `.zip` archives preserved)

## 1. Architecture Changes

Refactored the monolithic `backend/main.py` and `backend/tools.py` into a dependency-injected modular package under `backend/app/` while preserving `main:app` for Docker/Uvicorn compatibility:

- `backend/app/config.py` — Project isolation (`vaniops-hackathon` only), offline mode default, session/cost limits, quota-project validation.
- `backend/app/auth.py` — Prototype HMAC-SHA256 bearer auth (offline dev only), RBAC (`operator`, `supervisor`), origin allowlist, fail-closed cloud guard.
- `backend/app/audit.py` — Structured JSON audit & telemetry logger with secret redaction.
- `backend/app/fixtures.py` — Synthetic local fixtures (`synthetic: True`, `fixture_source: "m1_local_synthetic"`).
- `backend/app/repository.py` — `EnterpriseRepository` protocol, `InMemoryEnterpriseRepository`, disabled `FirestoreEnterpriseRepository` stub.
- `backend/app/tools.py` — Read-only `search_enterprise_knowledge` and `check_spare_inventory` with explicit `NOT_FOUND` and disabled write tools; `backend/tools.py` compatibility shim also blocks all write calls.
- `backend/app/voice_provider.py` — `OfflineMockVoiceProvider` (responses labeled `simulated: True`, `synthetic: True`) and disabled `DisabledVertexLiveProvider`.
- `backend/app/ws_session.py` — Session concurrency/duration/payload/audio guards and cleanup.
- `backend/app/routes.py` & `backend/app/factory.py` — FastAPI app factory, CORS allowlist, sanitized error handler, HTTP & WS routes.

## 2. Automated Verification Results (M1.9)

- `.\.venv\Scripts\python.exe -m compileall -q backend\app backend\main.py backend\tools.py backend\tests` — Exited `0`
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.` (Exited `0`)
- `.\.venv\Scripts\python.exe -m pytest -v` (in `backend/`) — **37 passed, 0 failed, 0 skipped** in `4.92s`

## 3. Local Runtime Smoke Test Results (`127.0.0.1:18080`)

**Procedure & Clients Used:**
- Server launched locally from `backend/` via `.\.venv\Scripts\python.exe -u -m uvicorn main:app --host 127.0.0.1 --port 18080`.
- HTTP checks executed with `httpx.Client(trust_env=False)` (bypassing any local proxy environment variables).
- WebSocket checks executed with `websockets.asyncio.client.connect` (`websockets==13.1`) passing `origin="http://localhost:3000"` and `additional_headers={"Authorization": "Bearer <token>"}`.
- Server process terminated cleanly after probes (`proc.terminate()`).

**Observed Results:**
- `GET /health`: `200` (`offline_mode=True`, `project='vaniops-hackathon'`, `write_tools_enabled=False`)
- `GET /state` (unauthenticated): `401`
- `POST /auth/dev-token`: `200` (token issued)
- `GET /state` (authenticated): `200` (`kb=3`, `inv=3`, `wo=1` synthetic fixtures)
- `WS /ws/live` (unauthenticated): Rejected (`InvalidStatus`)
- `WS /ws/live` (authenticated): Connected, received `transcript` (`simulated=True`, `[offline-mock] Received: smoke test`) and `audio_out`
- Spawned `uvicorn` process terminated cleanly (`proc.terminate()`).

## 4. Recommended M2 Next Steps (Awaiting Owner Approval)

1. Decide on production auth mechanism (Firebase Auth / Identity Platform / Cloud IAP) and browser WebSocket connection-ticket endpoint (`POST /ws/ticket`).
2. Wire `FirestoreEnterpriseRepository` with ADC vs. Cloud Run service-account credential validation and bounded indexed queries.
3. Verify `gemini-2.5-flash-native-audio-preview-12-2025` vs. `Gemini 3.8 Live` in `vaniops-hackathon` staging (`us-central1`).
4. Implement persistent audit sink and M4 work-order confirmation state machine before enabling any write tools.
