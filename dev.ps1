# Local dev run without Docker (PowerShell): PostgreSQL check + Antigravity runner + FastAPI :8000 + Vite :5173.
#
#   .\dev.ps1
#
# Ctrl+C stops the runner, backend, and Vite server. Postgres keeps running as a Windows service.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$PgReady = "C:\Program Files\PostgreSQL\16\bin\pg_isready.exe"
$Py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$FrontendDir = Join-Path $PSScriptRoot "frontend"

# 1. Postgres — auto-starts at boot, so this only matters after a manual stop.
if (Test-Path $PgReady) {
    & $PgReady -h 127.0.0.1 -p 5432 -q
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Postgres is down; starting the service (needs an elevated shell) ..."
        net start postgresql-x64-16
        & $PgReady -h 127.0.0.1 -p 5432
        if ($LASTEXITCODE -ne 0) { exit 1 }
    }
}

if (-not (Test-Path $Py)) {
    Write-Error "missing .venv - create it with: python3.13 -m venv .venv && .\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt"
    exit 1
}
if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
    Write-Error "missing frontend deps - run: Push-Location frontend; npm install --no-package-lock; Pop-Location"
    exit 1
}

$procs = @()
$hasAgy = [bool](Get-Command agy -ErrorAction SilentlyContinue)

try {
    # 2. Local Antigravity CLI runner (when `agy` is installed).
    # Passes the deny list per call via `agy --settings` (JN_AGY_SESSION_SETTINGS=1)
    # so your personal ~/.gemini/antigravity-cli/settings.json is never overwritten.
    if ($hasAgy) {
        if (-not $env:JN_ANTIGRAVITY_RUNNER_URL) {
            $env:JN_ANTIGRAVITY_RUNNER_URL = "http://127.0.0.1:8001"
        }
        $prevProvider = $env:JN_RUNNER_PROVIDER
        $prevSession = $env:JN_AGY_SESSION_SETTINGS
        try {
            $env:JN_RUNNER_PROVIDER = "antigravity_cli"
            $env:JN_AGY_SESSION_SETTINGS = "1"
            $procs += Start-Process -FilePath $Py -NoNewWindow -PassThru -ArgumentList @(
                "-m", "uvicorn", "backend.cli_runner.server:app",
                "--host", "127.0.0.1", "--port", "8001"
            )
        } finally {
            if ($null -eq $prevProvider) { Remove-Item Env:JN_RUNNER_PROVIDER -ErrorAction SilentlyContinue } else { $env:JN_RUNNER_PROVIDER = $prevProvider }
            if ($null -eq $prevSession) { Remove-Item Env:JN_AGY_SESSION_SETTINGS -ErrorAction SilentlyContinue } else { $env:JN_AGY_SESSION_SETTINGS = $prevSession }
        }
    }

    # 3. Backend and frontend (HMR).
    # Do NOT pass --reload on Windows: uvicorn --reload sets WindowsSelectorEventLoopPolicy,
    # which lacks asyncio.create_subprocess_exec and breaks Playwright (PDF export, scraping).
    $procs += Start-Process -FilePath $Py -NoNewWindow -PassThru -ArgumentList @(
        "-m", "uvicorn", "backend.main:app",
        "--host", "127.0.0.1", "--port", "8000"
    )
    $procs += Start-Process -FilePath "npm.cmd" -WorkingDirectory $FrontendDir -NoNewWindow -PassThru -ArgumentList @(
        "run", "dev", "--", "--host", "127.0.0.1", "--port", "5173"
    )

    Write-Host ""
    Write-Host "  dashboard  http://127.0.0.1:5173   (Vite, proxies /api -> :8000)"
    Write-Host "  API        http://127.0.0.1:8000/health"
    if ($hasAgy) {
        Write-Host "  agy runner http://127.0.0.1:8001/health"
    }
    Write-Host ""
    Write-Host "Press Ctrl+C to stop all services."

    while ($procs | Where-Object { -not $_.HasExited }) {
        Start-Sleep -Milliseconds 400
    }
} finally {
    foreach ($p in $procs) {
        if ($p -and -not $p.HasExited) {
            & taskkill /PID $p.Id /T /F 2>$null | Out-Null
        }
    }
}
