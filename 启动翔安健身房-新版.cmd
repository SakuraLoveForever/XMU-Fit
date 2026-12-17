@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Please run setup.ps1 first.
  pause
  exit /b 1
)
if not exist "desktop\Fitness.exe" (
  powershell.exe -NoProfile -File "%~dp0backend\windows\build.ps1"
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
start "" "%~dp0desktop\Fitness.exe"
