@echo off
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-AIQAWorker.ps1"
if errorlevel 1 (
  echo AIQA Worker setup could not finish. See the message above.
  pause
  exit /b 1
)
pause
