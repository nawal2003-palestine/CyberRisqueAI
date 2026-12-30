@echo off
REM CyberRisk AI - double-click to start (add -WithN8n to also start n8n)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_windows.ps1" %*
pause
