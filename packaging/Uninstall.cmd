@echo off
rem Uninstall NekoRadar. The work is done by _internal\uninstall.ps1.
cd /d "%TEMP%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0_internal\uninstall.ps1"
