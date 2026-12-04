[CmdletBinding()]
param(
    [int]$Port = 18081
)

$ErrorActionPreference = "Stop"

if ($Port -lt 1024 -or $Port -gt 65535) {
    Write-Error "Port must be between 1024 and 65535. Got: $Port"
    exit 1
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Split-Path -Parent $ScriptDir
$RepoRoot = Split-Path -Parent $BackendDir
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Error "Project virtual environment not found at: $VenvPython"
    exit 1
}

# Check whether port is already occupied on 127.0.0.1 without terminating unrelated processes.
$tcpCheck = New-Object System.Net.Sockets.TcpClient
try {
    $iar = $tcpCheck.BeginConnect("127.0.0.1", $Port, $null, $null)
    $connected = $iar.AsyncWaitHandle.WaitOne(250, $false)
    if ($connected -and $tcpCheck.Connected) {
        $tcpCheck.EndConnect($iar)
        Write-Error "Port $Port on 127.0.0.1 is already in use. Choose another port with -Port <port>."
        exit 1
    }
}
catch {
    # Connection refused / unavailable means the port is free.
}
finally {
    $tcpCheck.Dispose()
}

# Enforce strict offline, loopback, and project-isolated environment.
$env:GCP_PROJECT_ID = "vaniops-hackathon"
$env:VANIOPS_DEPLOYMENT_MODE = "local"
$env:VANIOPS_BIND_HOST = "127.0.0.1"
$env:VANIOPS_OFFLINE_MODE = "true"
$env:VANIOPS_REPOSITORY_MODE = "synthetic_in_memory"
$env:VANIOPS_VOICE_PROVIDER = "offline_mock"
$env:VANIOPS_ALLOW_LIVE_MODEL_CALLS = "false"
$env:VANIOPS_ENABLE_LIVE_GEMINI = "false"
$env:VANIOPS_ENABLE_CLOUD_FIRESTORE = "false"
$env:VANIOPS_ENABLE_WRITE_TOOLS = "false"
$env:VANIOPS_ALLOW_DEV_AUTH = "true"
$env:VANIOPS_ALLOWED_ORIGINS = "http://127.0.0.1:$Port,http://localhost:$Port"

Write-Host "Starting VaniOps Offline Playground at http://127.0.0.1:$Port/" -ForegroundColor Cyan
Write-Host "Project: $env:GCP_PROJECT_ID | Mode: offline_mock | Origins: $env:VANIOPS_ALLOWED_ORIGINS" -ForegroundColor DarkGray

Push-Location $BackendDir
try {
    & $VenvPython -m uvicorn main:app --host 127.0.0.1 --port $Port
}
finally {
    Pop-Location
}
