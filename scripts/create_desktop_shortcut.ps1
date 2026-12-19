<#
.SYNOPSIS
    Creates a Windows Desktop shortcut "Quant Hydra.lnk" pointing to start_quant_hydra.bat
    with the minimalist S-curved dragon icon.
#>

$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptDir
$BatPath = Join-Path $Root "start_quant_hydra.bat"
$IcoPath = Join-Path $Root "frontend\public\quant_hydra.ico"

if (-not (Test-Path $BatPath)) {
    throw "Launcher batch file not found: $BatPath"
}
if (-not (Test-Path $IcoPath)) {
    Write-Host "Icon not found at $IcoPath — generating via scripts\generate_icon.py..."
    python (Join-Path $Root "scripts\generate_icon.py")
}

$DesktopDir = [Environment]::GetFolderPath('Desktop')
$ShortcutPath = Join-Path $DesktopDir "Quant Hydra.lnk"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $BatPath
$Shortcut.WorkingDirectory = $Root
$Shortcut.IconLocation = "$IcoPath,0"
$Shortcut.Description = "Launch Quant Hydra — Quantitative Trading Platform"
$Shortcut.WindowStyle = 1
$Shortcut.Save()

Write-Host "Created Desktop shortcut: $ShortcutPath" -ForegroundColor Green
Write-Host "  Target: $BatPath"
Write-Host "  Icon:   $IcoPath"
