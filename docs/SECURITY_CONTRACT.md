# VaniOps Security Contract (Milestone M1)

## 1. Security Issues Corrected in M1

1. **Arbitrary Project Overrides Removed:** `GCP_PROJECT_ID`, `GOOGLE_CLOUD_PROJECT`, `GCLOUD_PROJECT`, `CLOUDSDK_CORE_PROJECT`, and `GOOGLE_CLOUD_QUOTA_PROJECT` are validated against `vaniops-hackathon` only.
2. **Import-Time Cloud Initialization Eliminated:** Removed global `firestore.Client()` from module import paths.
3. **Endpoint Authentication Added:** `/state` and `/ws/live` require valid `Authorization: Bearer <token>` credentials; `/health` exposes only non-sensitive status metadata.
4. **Unrestricted CORS Fixed:** Replaced `allow_origins=["*"]` + `allow_credentials=True` with an explicit origin allowlist (`VANIOPS_ALLOWED_ORIGINS`) and `allow_credentials=False`.
5. **Pre-Accept WebSocket Auth & Origin Enforcement:** `/ws/live` validates `Origin`, rejects credentials in URL query parameters, verifies Bearer token, and checks session capacity **before** calling `websocket.accept()`.
6. **Model-Supplied Write Authorization Blocked:** `create_work_order`, `save_spoken_resolution_sop`, and `deduct_spare_inventory` are removed from `GEMINI_ACTIVE_TOOL_DECLARATIONS` and return `DISABLED` even if `confirmed_by_user=True`.
7. **Unbounded Fallbacks Removed:** Knowledge and inventory lookups return explicit `NOT_FOUND` with empty arrays on no match.
8. **Input & Payload Validation:** WebSocket frames (> 64 KiB), invalid JSON, invalid base64, oversized decoded audio (> 16 KiB), and oversized queries are rejected.
9. **Sanitized Errors & Redacted Audit Logs:** Raw exceptions are never sent to HTTP/WebSocket clients; audit logs redact `token`, `authorization`, `secret`, `password`, `api_key`, and `credential`.

## 2. Prototype vs. Production Authentication

- **M1 Implemented (Offline Dev Only):** Signed HMAC-SHA256 bearer tokens issued via `POST /auth/dev-token` only when `VANIOPS_OFFLINE_MODE=true` and `VANIOPS_ALLOW_DEV_AUTH=true`.
- **Fail-Closed Cloud Guard:** If `VANIOPS_OFFLINE_MODE=false`, `allow_dev_auth=True` raises `ConfigurationError`, and `cloud_auth_configured=False` raises `ConfigurationError`.
- **Proposed Production Integration (M2/M3, Not Provisioned in M1):** Integrate Google Cloud Identity Platform / Firebase Authentication (JWT verification against Google public keys, custom claims for `role: "operator" | "supervisor"`, short-lived ID tokens) or Cloud IAP for dashboard routes.

## 3. Browser-Compatible WebSocket Authentication Design (M2)

Native browser `WebSocket` APIs cannot attach arbitrary `Authorization: Bearer` headers during the upgrade handshake, and reusable access tokens must **never** be placed in URL query strings (which leak into browser history, proxy logs, and server access logs).

For M2 browser clients, adopt one of the following:
1. **Recommended — Short-Lived, Single-Use Connection Ticket (`POST /ws/ticket`):**
   - Browser sends authenticated HTTPS `POST /ws/ticket` with `Authorization: Bearer <id_token>`.
   - Server validates the principal, issues an opaque single-use ticket bound to `(subject, role, origin)` with a 30-second TTL, and stores it in a short-lived server store.
   - Browser opens `/ws/live` passing the single-use ticket via `Sec-WebSocket-Protocol` (or a one-time handshake header/subprotocol), and the server atomically consumes and invalidates the ticket before `websocket.accept()`.
2. **Alternative — Protected Session Cookie:**
   - Issue an `HttpOnly; Secure; SameSite=Strict` session cookie over HTTPS, validated alongside `Origin` on the WebSocket upgrade request before `websocket.accept()`.

## 4. Remaining Security Issues (Tracked for M2+)

- Rate limiting per IP / operator at HTTP ingress (Cloud Armor / API Gateway) is not yet implemented.
- Persistent audit log sink (Cloud Logging / immutable Firestore audit collection) is deferred to M2+.
- Production OIDC/JWT signature verification is not yet wired (fails closed in cloud mode).
