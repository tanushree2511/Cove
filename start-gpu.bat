@echo off
rem Double-click to start Cove on the GPU. Options are described in start-gpu.ps1.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-gpu.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" if "%~1"=="" pause
exit /b %RC%
