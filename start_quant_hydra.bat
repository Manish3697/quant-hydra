@echo off
title Quant Hydra Launcher
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_quant_hydra.ps1"
if errorlevel 1 (
    echo.
    echo [Quant Hydra] Startup failed. Review any error messages above.
    pause
)
