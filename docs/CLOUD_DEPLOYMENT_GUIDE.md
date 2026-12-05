# VaniOps — Secure Google Cloud Run Deployment Guide (GitHub CI/CD)

This guide deploys **VaniOps** to **Google Cloud Run** (`vaniops-backend`, `us-central1`) in `vaniops-hackathon` (`1019269652662`) **directly from GitHub** (`https://github.com/bhavarkar/VaniOps`), with **zero service-account JSON keys** and **zero secrets in Git**.

---

## 1. Security Model
- **No `.json` Service Account Keys:** Cloud Run uses a dedicated attached Service Account (`vaniops-runner@vaniops-hackathon.iam.gserviceaccount.com`).
- **No Secrets in Git:** `VANIOPS_AUTH_SECRET` and `VANIOPS_DEMO_PASSCODE` live in **Google Secret Manager** and are injected at runtime via `--set-secrets`.
- **Fail-Closed Cloud Auth:** `/auth/dev-token` is disabled in `cloud` mode. Operators authenticate via `POST /auth/demo-login` using the Secret Manager passcode, receiving a signed HMAC-SHA256 bearer token and a 30s single-use WebSocket ticket.
- **Strict Origin Allowlist:** `VANIOPS_ALLOWED_ORIGINS` is locked to your exact Cloud Run URL (never `*`).
- **Cost Guards:** `--min-instances=0`, `--max-instances=2`, `60s` live session cap, and `2` concurrent live sessions.

---

## 2. One-Time GCP Setup (PowerShell)

Run these commands once in an authorized `vaniops-hackathon` shell:

```powershell
$PROJECT_ID = "vaniops-hackathon"
$REGION = "us-central1"
$SA_NAME = "vaniops-runner"
$SA_EMAIL = "$SA_NAME@$PROJECT_ID.iam.gserviceaccount.com"

# 1. Enable required APIs
gcloud services enable `
  run.googleapis.com `
  cloudbuild.googleapis.com `
  artifactregistry.googleapis.com `
  secretmanager.googleapis.com `
  aiplatform.googleapis.com `
  firestore.googleapis.com `
  --project=$PROJECT_ID

# 2. Create dedicated least-privilege Service Account (no JSON keys)
gcloud iam service-accounts create $SA_NAME `
  --display-name="VaniOps Cloud Run Runner" `
  --project=$PROJECT_ID

foreach ($role in @(
  "roles/aiplatform.user",
  "roles/datastore.user",
  "roles/secretmanager.secretAccessor",
  "roles/logging.logWriter"
)) {
  gcloud projects add-iam-policy-binding $PROJECT_ID `
    --member="serviceAccount:$SA_EMAIL" `
    --role="$role"
}

# 3. Create secrets in Secret Manager (enter your own strong values)
# Generate a random 48-byte hex secret for VANIOPS_AUTH_SECRET:
$authSecret = -join ((1..48) | ForEach-Object { "{0:x2}" -f (Get-Random -Maximum 256) })
$authSecret | gcloud secrets create vaniops-auth-secret --data-file=- --project=$PROJECT_ID

# Set your demo passcode (minimum 8 characters, e.g. prompt securely):
$passcode = Read-Host "Enter VaniOps Demo Passcode (min 8 chars)" -AsSecureString
$plainPass = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($passcode))
$plainPass | gcloud secrets create vaniops-demo-passcode --data-file=- --project=$PROJECT_ID

# 4. Grant Cloud Build service account permission to deploy Cloud Run
$PROJECT_NUMBER = "1019269652662"
$CB_SA = "$PROJECT_NUMBER@cloudbuild.gserviceaccount.com"
gcloud projects add-iam-policy-binding $PROJECT_ID --member="serviceAccount:$CB_SA" --role="roles/run.admin"
gcloud iam service-accounts add-iam-policy-binding $SA_EMAIL --member="serviceAccount:$CB_SA" --role="roles/iam.serviceAccountUser" --project=$PROJECT_ID
```

---

## 3. Connect GitHub -> Cloud Build Trigger

1. Open **Google Cloud Console -> Cloud Build -> Triggers** (project `vaniops-hackathon`, region `us-central1` or `global`).
2. Click **Connect Repository** -> **GitHub** -> authorize and select **`bhavarkar/VaniOps`**.
3. Click **Create Trigger**:
   - **Name:** `vaniops-deploy-main`
   - **Event:** Push to a branch (`^main$`)
   - **Configuration:** Cloud Build configuration file (`/cloudbuild.yaml`)
4. Click **Run** (or push a commit to `main`).
5. After the first deploy finishes, copy the exact **Cloud Run Service URL** (e.g. `https://vaniops-backend-xxxx-uc.a.run.app`) and update the trigger's `_ALLOWED_ORIGINS` substitution variable to match that exact URL, then re-run once so CORS and WebSocket `Origin` checks match.
