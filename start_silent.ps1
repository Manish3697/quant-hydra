<#
.SYNOPSIS
    Silent, Fast, Single-Instance Windows Launcher for Quant Hydra.
.DESCRIPTION
    - Explicitly sets working directories to Quant Hydra root and backend/ for FastAPI.
    - Resolves Python cleanly: backend\.venv\Scripts\python.exe -> .venv\Scripts\python.exe -> validated python.
    - Starts FastAPI (`python -m uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log`) hidden
      (`CREATE_NO_WINDOW | DETACHED_PROCESS`) logging all output & tracebacks to logs/backend.log.
    - Starts Next.js production server (`next start -H 127.0.0.1 -p 3000`) in parallel (auto-rebuilds only if stale).
    - Polls BOTH http://127.0.0.1:8000/api/health AND http://127.0.0.1:3000 for up to 15 seconds.
    - If port 8000 fails to become healthy within 15 seconds, opens logs/backend.log and displays the error.
#>

param(
    [switch]$NoBrowser,
    [switch]$Rebuild
)

$ErrorActionPreference = 'SilentlyContinue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$BackendDir = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "frontend"
$AppUrl = "http://127.0.0.1:3000"
$HealthUrl = "http://127.0.0.1:8000/api/health"

$LogsDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
$BackendLog = Join-Path $LogsDir "backend.log"
$FrontendLog = Join-Path $LogsDir "frontend.log"

function Open-BrowserTab {
    param([string]$Url)
    if ($NoBrowser) { return }

    $ChromeCandidates = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
    )
    $ChromeExe = $null
    foreach ($c in $ChromeCandidates) {
        if ($c -and (Test-Path $c)) {
            $ChromeExe = $c
            break
        }
    }
    if (-not $ChromeExe) {
        $ChromeCmd = Get-Command chrome -ErrorAction SilentlyContinue
        if ($ChromeCmd) { $ChromeExe = $ChromeCmd.Source }
    }

    if ($ChromeExe) {
        $ChromeRunning = [bool](Get-Process -Name "chrome" -ErrorAction SilentlyContinue | Select-Object -First 1)
        if ($ChromeRunning) {
            Start-Process -FilePath $ChromeExe -ArgumentList $Url | Out-Null
        } else {
            Start-Process -FilePath $ChromeExe -ArgumentList @('--profile-directory=Default', $Url) | Out-Null
        }
        return
    }

    Start-Process $Url | Out-Null
}

function Test-PortListening {
    param([int]$Port)
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    return [bool]$conn
}

function Test-BackendHealth {
    try {
        $resp = Invoke-WebRequest -Uri $HealthUrl -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
        return ($resp.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Test-FrontendHealth {
    try {
        $resp = Invoke-WebRequest -Uri $AppUrl -Method Head -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400)
    } catch {
        return $false
    }
}

function Show-StartupError {
    param([string]$Message, [string]$LogFile)
    if ($LogFile -and (Test-Path $LogFile)) {
        try { Start-Process notepad.exe -ArgumentList $LogFile | Out-Null } catch {}
    }
    try {
        $wshell = New-Object -ComObject WScript.Shell
        $wshell.Popup($Message, 0, "Quant Hydra Startup Error", 16) | Out-Null
    } catch {}
}

function Resolve-PythonExecutable {
    # 1. Explicit virtual environment priority: backend\.venv -> .venv
    $VenvCandidates = @(
        (Join-Path $Root "backend\.venv\Scripts\python.exe"),
        (Join-Path $Root ".venv\Scripts\python.exe")
    )
    foreach ($vp in $VenvCandidates) {
        if ($vp -and (Test-Path $vp)) {
            return $vp
        }
    }

    # 2. Only if no .venv exists: collect system python candidates and pick the first with FastAPI/Uvicorn deps
    $Candidates = New-Object System.Collections.Generic.List[string]
    $PathPy = Get-Command python -All -ErrorAction SilentlyContinue
    foreach ($item in $PathPy) {
        if ($item.Source -and ($item.Source -notlike "*WindowsApps*") -and (Test-Path $item.Source)) {
            if (-not $Candidates.Contains($item.Source)) { $Candidates.Add($item.Source) }
        }
    }
    foreach ($known in @(
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:ProgramFiles\Python312\python.exe",
        "C:\Python312\python.exe"
    )) {
        if ($known -and (Test-Path $known) -and (-not $Candidates.Contains($known))) {
            $Candidates.Add($known)
        }
    }

    foreach ($cand in $Candidates) {
        & $cand -c "import fastapi, uvicorn, aiosqlite, pandas, pyarrow, httpx, websockets" *> $null
        if ($LASTEXITCODE -eq 0) {
            return $cand
        }
    }
    if ($Candidates.Count -gt 0) { return $Candidates[0] }
    return $null
}

# 1. Single-Instance Health Fast Path (<0.5s when BOTH 8000 /api/health & 3000 respond)
$BackendHealthy = Test-BackendHealth
$FrontendHealthy = Test-FrontendHealth
if ($BackendHealthy -and $FrontendHealthy -and -not $Rebuild) {
    Open-BrowserTab -Url $AppUrl
    exit 0
}

# 2. Resolve Python + Node executables
$PythonExe = Resolve-PythonExecutable
if (-not $PythonExe) {
    $msg = "Quant Hydra could not find a Python executable (checked backend\.venv, .venv, and PATH)."
    Set-Content -Path $BackendLog -Value "[ERROR] $msg" -Encoding UTF8
    Show-StartupError -Message $msg -LogFile $BackendLog
    exit 1
}

$NextBin = Join-Path $FrontendDir "node_modules\next\dist\bin\next"
$NodeCmd = Get-Command node -ErrorAction SilentlyContinue
$NodeExe = if ($NodeCmd) { $NodeCmd.Source } else { "node.exe" }

# Clear any zombie port-8000 listener that failed /api/health so Uvicorn never hits Errno 10048
if (-not $BackendHealthy -and (Test-PortListening -Port 8000)) {
    $ZombiePids = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($zp in $ZombiePids) {
        if ($zp -and $zp -ne $PID) { Stop-Process -Id $zp -Force -ErrorAction SilentlyContinue }
    }
    Start-Sleep -Milliseconds 250
}

# 3. Check whether Next.js production build is missing or stale vs frontend/src
$BuildIdFile = Join-Path $FrontendDir ".next\BUILD_ID"
$NeedsBuild = [bool]$Rebuild -or (-not (Test-Path $BuildIdFile))
if (-not $NeedsBuild) {
    $BuildMtime = (Get-Item $BuildIdFile).LastWriteTime
    $NewerSrc = Get-ChildItem (Join-Path $FrontendDir "src") -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -gt $BuildMtime } |
        Select-Object -First 1
    if (-not $NewerSrc) {
        $NewerSrc = Get-Item (Join-Path $FrontendDir "package.json"), (Join-Path $FrontendDir "next.config.js"), (Join-Path $FrontendDir "next.config.mjs") -ErrorAction SilentlyContinue |
            Where-Object { $_.LastWriteTime -gt $BuildMtime } |
            Select-Object -First 1
    }
    if ($NewerSrc) { $NeedsBuild = $true }
}

# Helper to spawn hidden background server processes with CREATE_NO_WINDOW | DETACHED_PROCESS
function Start-HiddenServers {
    param([bool]$StartBe, [bool]$StartFe)
    if (-not $StartBe -and -not $StartFe) { return }

    $PySpawnCode = @"
import os, subprocess, sys
flags = 0x08000000 | 0x00000008
start_be = bool(int(os.environ.get('QH_START_BE', '0')))
start_fe = bool(int(os.environ.get('QH_START_FE', '0')))
root = r'''$Root'''
bdir = r'''$BackendDir'''
fdir = r'''$FrontendDir'''
if start_be:
    bf = open(r'''$BackendLog''', 'wb')
    bf.write(('[LAUNCHER] Python: ' + sys.executable + ' | CWD: ' + bdir + '\n').encode('utf-8'))
    bf.flush()
    env = os.environ.copy()
    env['PYTHONPATH'] = root + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    env['PYTHONUNBUFFERED'] = '1'
    subprocess.Popen(
        [sys.executable, '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', '8000', '--no-access-log', '--timeout-keep-alive', '120', '--limit-concurrency', '64'],
        cwd=bdir, env=env, stdin=subprocess.DEVNULL, stdout=bf, stderr=subprocess.STDOUT, creationflags=flags, close_fds=True
    )
if start_fe:
    ff = open(r'''$FrontendLog''', 'wb')
    subprocess.Popen(
        [r'''$NodeExe''', r'''$NextBin''', 'start', '-H', '127.0.0.1', '-p', '3000'],
        cwd=fdir, stdin=subprocess.DEVNULL, stdout=ff, stderr=subprocess.STDOUT, creationflags=flags, close_fds=True
    )
"@
    $env:QH_START_BE = if ($StartBe) { "1" } else { "0" }
    $env:QH_START_FE = if ($StartFe) { "1" } else { "0" }
    & $PythonExe -c $PySpawnCode
    Remove-Item Env:QH_START_BE -ErrorAction SilentlyContinue
    Remove-Item Env:QH_START_FE -ErrorAction SilentlyContinue
}

# 4. Start Backend immediately (even before any slow Next.js build) so port 8000 warms in parallel
if (-not $BackendHealthy) {
    Start-HiddenServers -StartBe $true -StartFe (-not $NeedsBuild -and -not $FrontendHealthy)
} elseif (-not $NeedsBuild -and -not $FrontendHealthy) {
    Start-HiddenServers -StartBe $false -StartFe $true
}

if ($NeedsBuild) {
    $FrontPids = Get-NetTCPConnection -LocalPort 3000 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($fp in $FrontPids) { if ($fp -and $fp -ne $PID) { Stop-Process -Id $fp -Force -ErrorAction SilentlyContinue } }
    Start-Sleep -Milliseconds 150
    $BuildScript = "import subprocess; log=open(r'''$FrontendLog''','wb'); p=subprocess.run(['npm','run','build'], cwd=r'''$FrontendDir''', shell=True, stdout=log, stderr=subprocess.STDOUT, creationflags=0x08000000); raise SystemExit(p.returncode)"
    & $PythonExe -c $BuildScript
    if ($LASTEXITCODE -ne 0) {
        Show-StartupError -Message "Next.js production build failed. Inspect logs\frontend.log for details." -LogFile $FrontendLog
        exit 1
    }
    Start-HiddenServers -StartBe $false -StartFe $true
}

# 5. Poll BOTH http://127.0.0.1:8000/api/health AND http://127.0.0.1:3000 for up to 15 seconds (75 x 200ms)
$Ready = $false
$BeOk = $false
$FeOk = $false
for ($i = 0; $i -lt 75; $i++) {
    if (-not $BeOk) { $BeOk = Test-BackendHealth }
    if (-not $FeOk) { $FeOk = Test-FrontendHealth }
    if ($BeOk -and $FeOk) {
        $Ready = $true
        break
    }
    Start-Sleep -Milliseconds 200
}

if ($Ready) {
    Open-BrowserTab -Url $AppUrl
    exit 0
}

# 6. Never hide startup errors: if port 8000 failed /api/health within 15s, open logs/backend.log & alert
if (-not $BeOk) {
    Add-Content -Path $BackendLog -Value "`r`n[LAUNCHER ERROR] FastAPI backend (http://127.0.0.1:8000/api/health) did not become healthy within 15 seconds." -Encoding UTF8
    $Tail = (Get-Content -Path $BackendLog -Tail 12 -ErrorAction SilentlyContinue) -join "`n"
    Show-StartupError -Message ("Quant Hydra backend failed to start on 127.0.0.1:8000 within 15s.`nLog opened: $BackendLog`n`nLast log lines:`n$Tail") -LogFile $BackendLog
    exit 1
}

if (-not $FeOk) {
    Add-Content -Path $FrontendLog -Value "`r`n[LAUNCHER ERROR] Next.js frontend (http://127.0.0.1:3000) did not become healthy within 15 seconds." -Encoding UTF8
    Show-StartupError -Message "Quant Hydra frontend failed to start on 127.0.0.1:3000 within 15s. Check logs\frontend.log." -LogFile $FrontendLog
    exit 1
}
