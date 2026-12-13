@echo off
setlocal
cd /d "%~dp0.."
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0download_models.ps1"
set "CODE=%ERRORLEVEL%"
if not "%~1"=="" pause
endlocal & exit /b %CODE%
