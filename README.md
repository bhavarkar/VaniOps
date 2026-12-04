# VaniOps — Vernacular Maintenance & Enterprise Knowledge Copilot

VaniOps is a voice-first, hands-free maintenance and enterprise knowledge copilot for Indian factory floors, developed by Team Data Agent for the Build with Google Gemini hackathon.

> **Current Milestone:** **M1 — Secure Backend Foundation (Offline Prototype)**
> All M1 functionality runs locally in **offline mode** (`VANIOPS_OFFLINE_MODE=true`) with synthetic fixtures and a mock voice provider. No Google Cloud APIs, Gemini APIs, or production Firestore instances are accessed in M1.

## Quick Start (Windows PowerShell)

### 1. Create a local virtual environment and install dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt -r backend\requirements-dev.txt
```

### 2. Run automated offline tests and syntax checks

```powershell
.\.venv\Scripts\python.exe -m compileall backend\app backend\main.py backend\tools.py backend\tests
.\.venv\Scripts\python.exe -m pip check
Push-Location backend
..\.venv\Scripts\python.exe -m pytest -v
Pop-Location
```

### 3. Start the local offline voice playground (recommended)

```powershell
powershell -ExecutionPolicy Bypass -File .\backend\scripts\start_offline_playground.ps1 -Port 18081
# Open http://127.0.0.1:18081/ in a local browser
```

Or start Uvicorn directly:

```powershell
Push-Location backend
..\.venv\Scripts\uvicorn.exe main:app --host 127.0.0.1 --port 8080
Pop-Location
```

In a second PowerShell window, verify the local health endpoint:

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8080/health
```

Issue a local development bearer token (offline dev mode only) and query `/state`:

```powershell
$resp = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/auth/dev-token -ContentType "application/json" -Body '{"subject":"op-101","role":"operator"}'
Invoke-RestMethod -Uri http://127.0.0.1:8080/state -Headers @{ Authorization = "Bearer $($resp.access_token)" }
```

## Documentation Index

- [Architecture](docs/ARCHITECTURE.md)
- [Security Contract](docs/SECURITY_CONTRACT.md)
- [Cloud Project Contract](docs/CLOUD_PROJECT_CONTRACT.md)
- [Voice Session Contract](docs/VOICE_SESSION_CONTRACT.md)
- [Work-Order Safety Contract](docs/WORK_ORDER_SAFETY_CONTRACT.md)
- [M1 Handover Report](docs/M1_HANDOVER.md)
