@echo off
if not exist "%~dp0Setup files\WorkerSetupDialog.ps1" (
  echo Extract the entire AIQA Worker ZIP, then open Install AIQA Worker from the extracted folder.
  pause
  exit /b 1
)
start "" "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File "%~dp0Setup files\WorkerSetupDialog.ps1"
