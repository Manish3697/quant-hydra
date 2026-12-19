' Quant Hydra — Silent Background Server Stopper
' Calls /api/system/shutdown and ensures ports 3000 & 8000 stop cleanly with zero CMD windows.
Option Explicit

Dim shell, psCmd
Set shell = CreateObject("WScript.Shell")

psCmd = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -Command """ & _
        "try { Invoke-WebRequest -Uri 'http://127.0.0.1:8000/api/system/shutdown' -Method Post -TimeoutSec 2 -UseBasicParsing | Out-Null } catch {}; " & _
        "Start-Sleep -Milliseconds 300; " & _
        "$pids = Get-NetTCPConnection -LocalPort 8000,3000 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique; " & _
        "foreach ($p in $pids) { if ($p) { try { Stop-Process -Id $p -Force -ErrorAction SilentlyContinue } catch {} } }"""

shell.Run psCmd, 0, False
