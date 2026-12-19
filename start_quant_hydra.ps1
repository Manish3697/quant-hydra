<#
.SYNOPSIS
    One-Click Production Startup & Auto-Setup Launcher for Quant Hydra.
.DESCRIPTION
    1. Kills stale processes on ports 8000 & 3000 cleanly
    2. Verifies Python packages, Node modules, dragon icon, & logs/ directory
    3. Starts FastAPI (`uvicorn api.main:app --host 0.0.0.0 --port 8000`) -> logs/backend_boot.log
       and waits until http://127.0.0.1:8000/api/health returns 200 OK
    4. Builds Next.js once if frontend/.next/BUILD_ID is missing (or source is newer),
       then starts Next.js production server (`npm run start -- -p 3000`) -> logs/frontend_boot.log
    5. Waits for http://127.0.0.1:3000 -> 200 OK and opens http://localhost:3000
#>

param(
    [switch]$Rebuild,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host ""
Write-Host "  ===================================================" -ForegroundColor White
Write-Host "   QUANT HYDRA  |  Instant Production Launcher" -ForegroundColor Cyan
Write-Host "  ===================================================" -ForegroundColor White
Write-Host ""

# 1. Resolve Python executable (backend\.venv -> .venv -> validated system python)
$PythonExe = $null
foreach ($vp in @(
    (Join-Path $Root "backend\.venv\Scripts\python.exe"),
    (Join-Path $Root ".venv\Scripts\python.exe")
)) {
    if (Test-Path $vp) { $PythonExe = $vp; break }
}
if (-not $PythonExe) {
    $PyCandidates = New-Object System.Collections.Generic.List[string]
    foreach ($item in (Get-Command python -All -ErrorAction SilentlyContinue)) {
        if ($item.Source -and ($item.Source -notlike "*WindowsApps*") -and (Test-Path $item.Source) -and (-not $PyCandidates.Contains($item.Source))) {
            $PyCandidates.Add($item.Source)
        }
    }
    foreach ($known in @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe", "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe", "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe")) {
        if ((Test-Path $known) -and (-not $PyCandidates.Contains($known))) { $PyCandidates.Add($known) }
    }
    foreach ($cand in $PyCandidates) {
        & $cand -c "import fastapi, uvicorn, aiosqlite, pandas, pyarrow, httpx, websockets" 2>$null
        if ($LASTEXITCODE -eq 0) { $PythonExe = $cand; break }
    }
    if (-not $PythonExe -and $PyCandidates.Count -gt 0) { $PythonExe = $PyCandidates[0] }
    if (-not $PythonExe) {
        Write-Host "[ERROR] Python was not found in PATH." -ForegroundColor Red
        exit 1
    }
}
Write-Host "[1/6] Python: $PythonExe" -ForegroundColor Gray

# 2. Verify Python & Node dependencies + Icon + Logs directory
Write-Host "[2/6] Checking dependencies & directories..." -ForegroundColor Yellow
& $PythonExe -c "import fastapi, uvicorn, pandas, pyarrow, httpx, aiosqlite, websockets, PIL, yaml" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "      Installing missing Python dependencies..." -ForegroundColor Cyan
    & $PythonExe -m pip install -r (Join-Path $Root "requirements.txt")
    if ($LASTEXITCODE -ne 0) { exit 1 }
}

$FrontendDir = Join-Path $Root "frontend"
$NodeModules = Join-Path $FrontendDir "node_modules"
if (-not (Test-Path $NodeModules)) {
    Write-Host "      Installing Node.js packages in frontend/..." -ForegroundColor Cyan
    Push-Location $FrontendDir
    npm install
    $npmExit = $LASTEXITCODE
    Pop-Location
    if ($npmExit -ne 0) { exit 1 }
}

$IcoFile = Join-Path $FrontendDir "public\quant_hydra.ico"
if (-not (Test-Path $IcoFile)) {
    & $PythonExe (Join-Path $Root "scripts\generate_icon.py")
}

$LogsDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
$BackendLog = Join-Path $LogsDir "backend_boot.log"
$FrontendLog = Join-Path $LogsDir "frontend_boot.log"

# 3. Kill stale processes on ports 8000 & 3000 BEFORE touching .next or starting services
Write-Host "[3/6] Stopping stale processes on ports 8000 & 3000..." -ForegroundColor Yellow
$PortOwners = Get-NetTCPConnection -LocalPort 8000,3000 -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique
foreach ($PidItem in $PortOwners) {
    if ($PidItem -and $PidItem -ne $PID) {
        try {
            Stop-Process -Id $PidItem -Force -ErrorAction SilentlyContinue
        } catch {}
    }
}
Start-Sleep -Milliseconds 400

# 4. Launch FastAPI Backend on 127.0.0.1:8000 with log redirection (from backend/)
Write-Host "[4/6] Starting FastAPI backend (127.0.0.1:8000)..." -ForegroundColor Yellow
"" | Set-Content -Path $BackendLog -Encoding UTF8
$BackendDir = Join-Path $Root "backend"
$BackendArgs = "/c `"set PYTHONPATH=$Root&& `"$PythonExe`" -m uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log --timeout-keep-alive 120 --limit-concurrency 64 > `"$BackendLog`" 2>&1`""
Start-Process -FilePath "cmd.exe" -ArgumentList $BackendArgs -WorkingDirectory $BackendDir -WindowStyle Minimized | Out-Null

$BackendReady = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8000/api/health" -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
        if ($resp.StatusCode -eq 200) {
            $BackendReady = $true
            break
        }
    } catch {}
    Start-Sleep -Milliseconds 300
}

if (-not $BackendReady) {
    Write-Host "[ERROR] Backend failed to become healthy within timeout. Logs ($BackendLog):" -ForegroundColor Red
    if (Test-Path $BackendLog) { Get-Content $BackendLog -Tail 40 }
    exit 1
}
Write-Host "      Backend ONLINE -> http://127.0.0.1:8000 (log: logs/backend_boot.log)" -ForegroundColor Green

# 5. Auto-rebuild Next.js production bundle if BUILD_ID missing or any frontend/src file is newer
$BuildIdFile = Join-Path $FrontendDir ".next\BUILD_ID"
$BuildReason = ""
$NeedsBuild = $false
if ($Rebuild) {
    $NeedsBuild = $true
    $BuildReason = "-Rebuild requested"
} elseif (-not (Test-Path $BuildIdFile)) {
    $NeedsBuild = $true
    $BuildReason = "frontend/.next/BUILD_ID missing"
} else {
    $BuildMtime = (Get-Item $BuildIdFile).LastWriteTime
    $NewerSrcFile = Get-ChildItem (Join-Path $FrontendDir "src") -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -gt $BuildMtime } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if (-not $NewerSrcFile) {
        $NewerSrcFile = Get-Item (Join-Path $FrontendDir "package.json"), (Join-Path $FrontendDir "next.config.js") -ErrorAction SilentlyContinue |
            Where-Object { $_.LastWriteTime -gt $BuildMtime } |
            Select-Object -First 1
    }
    if ($NewerSrcFile) {
        $NeedsBuild = $true
        $BuildReason = "updated file $($NewerSrcFile.Name) ($($NewerSrcFile.LastWriteTime.ToString('HH:mm:ss'))) > BUILD_ID ($($BuildMtime.ToString('HH:mm:ss')))"
    }
}

Write-Host "[5/6] Checking Next.js production build..." -ForegroundColor Yellow
if ($NeedsBuild) {
    Write-Host "      Rebuilding production bundle ($BuildReason)..." -ForegroundColor Cyan
    Push-Location $FrontendDir
    npm run build
    $buildExit = $LASTEXITCODE
    Pop-Location
    if ($buildExit -ne 0) {
        Write-Host "[ERROR] Next.js production build failed." -ForegroundColor Red
        exit 1
    }
} else {
    Write-Host "      Next.js production build is up to date." -ForegroundColor Green
}

# 6. Start Next.js production server (`npm run start`) with log redirection
Write-Host "[6/6] Starting Next.js production server (port 3000)..." -ForegroundColor Yellow
"" | Set-Content -Path $FrontendLog -Encoding UTF8
$FrontendArgs = "/c `"npm run start > `"$FrontendLog`" 2>&1`""
Start-Process -FilePath "cmd.exe" -ArgumentList $FrontendArgs -WorkingDirectory $FrontendDir -WindowStyle Minimized | Out-Null

$FrontendReady = $false
for ($j = 0; $j -lt 60; $j++) {
    try {
        $fResp = Invoke-WebRequest -Uri "http://127.0.0.1:3000" -TimeoutSec 3 -UseBasicParsing -ErrorAction Stop
        if ($fResp.StatusCode -eq 200) {
            $FrontendReady = $true
            break
        }
    } catch {}
    Start-Sleep -Milliseconds 300
}

if (-not $FrontendReady) {
    Write-Host "[ERROR] Frontend failed to start cleanly. Logs ($FrontendLog):" -ForegroundColor Red
    if (Test-Path $FrontendLog) { Get-Content $FrontendLog -Tail 40 }
    exit 1
}

Write-Host "      Frontend READY -> http://localhost:3000 (log: logs/frontend_boot.log)" -ForegroundColor Green
if (-not $NoBrowser) {
    Start-Process "http://localhost:3000"
}
Start-Sleep -Seconds 1
exit 0
