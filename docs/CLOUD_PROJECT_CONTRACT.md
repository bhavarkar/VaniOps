# VaniOps Cloud Project Contract

## 1. Authorized Project Isolation

- **Authorized Project ID:** `vaniops-hackathon`
- **Authorized Project Number:** `1019269652662`
- **Cloud Run Service / Region:** `vaniops-backend` / `us-central1`
- **Firestore Database / Location:** `(default)` / `nam5`
- **Artifact Registry:** `cloud-run-source-deploy`
- **Source Bucket:** `run-sources-vaniops-hackathon-us-central1`
- **Configured Gemini Model:** `gemini-2.5-flash-native-audio-preview-12-2025` (referred to in project brief as `gemini-live-2.5-flash-native-audio`)

No other Google Cloud project may be used as a primary target or fallback. `backend/app/config.py` enforces `validate_project_environment()` and `validate_credential_quota_project()`.

### Local ADC Quota Project vs. Cloud Run Service-Account Authentication

- **Local Development (User ADC):** `google.auth.default()` returns user credentials whose `quota_project_id` must explicitly equal `vaniops-hackathon` so local SDK calls are never billed to an unrelated project.
- **Cloud Run Runtime (Service Account):** On Cloud Run, `google.auth.default()` returns Compute Engine / metadata-server credentials for the service's attached service account, where `quota_project_id` is typically `None` and billing/attribution is governed by the service account's host project (`vaniops-hackathon`) and the explicit `project="vaniops-hackathon"` client parameter. In M2, `validate_credential_quota_project()` must allow metadata service-account credentials whose `service_account_email` belongs to `vaniops-hackathon` while continuing to require `quota_project_id == "vaniops-hackathon"` for user ADC credentials.

## 2. M1 Offline Guarantee

During Milestone M1:
- `VANIOPS_OFFLINE_MODE` defaults to `true`.
- `VANIOPS_ENABLE_LIVE_GEMINI` defaults to `false`.
- `VANIOPS_ENABLE_CLOUD_FIRESTORE` defaults to `false`.
- Zero Google Cloud APIs, Gemini APIs, or production Firestore operations were executed.

## 3. Future Model Verification Procedure (Do Not Execute in M1)

Before switching from `gemini-2.5-flash-native-audio-preview-12-2025` to a newer candidate (such as `Gemini 3.8 Live`):
1. Confirm the exact publisher model ID in Vertex AI Model Garden for `us-central1` under project `vaniops-hackathon`.
2. Verify `BidiGenerateContent` WebSocket support, `AUDIO` response modality, and `inputAudioTranscription`/`outputAudioTranscription` compatibility.
3. Run a controlled staging smoke test in `vaniops-hackathon` with budget alerts active.
4. Update `DEFAULT_GEMINI_LIVE_MODEL` only after empirical verification.
