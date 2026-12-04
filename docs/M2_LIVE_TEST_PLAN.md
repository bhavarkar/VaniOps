# VaniOps — M2 Live Test Plan & Cost Controls

## 1. Conservative Live-Test Defaults

When `VANIOPS_VOICE_PROVIDER=gemini_live` and `VANIOPS_ALLOW_LIVE_MODEL_CALLS=true`:
- **Authorized Project / Region:** `vaniops-hackathon` (`1019269652662`), `us-central1`
- **Bind Host:** Loopback only (`127.0.0.1` / `localhost` / `::1`)
- **Max Concurrent Live Sessions:** `1`
- **Max Live Session Duration:** `60` seconds
- **Automatic Reconnection / Model Fallback:** `0` retries, no silent model switching
- **Disabled Features:** No video/avatar generation, no external search grounding, no embeddings, no Firestore (`synthetic_in_memory` only), no write tools.

> These application-level controls do **not** constitute a global Google Cloud billing cap. Configure Cloud Billing Budgets & Alerts on `vaniops-hackathon` before live testing.

## 2. Isolated VaniOps ADC Setup Procedure (Owner-Authorized Only)

Do **not** modify the default global `gcloud` credential context (`%APPDATA%\gcloud`), so other Data Agent projects remain completely unaffected. Use an isolated VaniOps credential directory:

```powershell
$env:CLOUDSDK_CONFIG = "$env:LOCALAPPDATA\VaniOps\gcloud"
gcloud auth application-default login --project=vaniops-hackathon
gcloud auth application-default set-quota-project vaniops-hackathon
```

The backend (`load_isolated_adc_credentials()` in `backend/app/config.py`) loads credentials strictly from `%LOCALAPPDATA%\VaniOps\gcloud\application_default_credentials.json` (or `VANIOPS_GCLOUD_CONFIG_DIR`) and verifies `quota_project_id == "vaniops-hackathon"`.

## 3. Future Manual Live Smoke Test (Do Not Run Without Approval)

```powershell
$env:VANIOPS_OFFLINE_MODE="false"
$env:VANIOPS_VOICE_PROVIDER="gemini_live"
$env:VANIOPS_ALLOW_LIVE_MODEL_CALLS="true"
$env:GCP_PROJECT_ID="vaniops-hackathon"
$env:VANIOPS_GCLOUD_CONFIG_DIR="$env:LOCALAPPDATA\VaniOps\gcloud"
.\.venv\Scripts\python.exe backend\scripts\manual_live_smoke.py --authorize-live-test
```

## 4. Local Offline Playground Startup (Windows PowerShell 5.1)

```powershell
powershell -ExecutionPolicy Bypass -File .\backend\scripts\start_offline_playground.ps1 -Port 18081
# Open http://127.0.0.1:18081/ in a local browser
```
