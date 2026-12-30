@echo off
REM CyberRisk AI with n8n
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_windows.ps1" -WithN8n
pause
