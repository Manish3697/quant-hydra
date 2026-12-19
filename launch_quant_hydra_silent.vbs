' Quant Hydra — Silent Zero-Console Windows Launcher
' Double-clicking or launching via Desktop shortcut starts backend & frontend silently
' with zero CMD/PowerShell windows and opens Quant Hydra in Chrome.
Option Explicit

Dim fso, shell, rootDir, psScript, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

rootDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = rootDir
psScript = fso.BuildPath(rootDir, "start_silent.ps1")

cmd = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & psScript & """"
' Window style 0 = completely hidden; bWaitOnReturn = False
shell.Run cmd, 0, False
