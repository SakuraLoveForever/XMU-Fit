@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Please run setup.ps1 first.
  pause
  exit /b 1
)
if not exist "desktop\Fitness.exe" (
  powershell.exe -NoProfile -File "%~dp0desktop\build.ps1"
  if errorlevel 1 exit /b 1
)
if not exist "desktop\web\index.html" (
  powershell.exe -NoProfile -File "%~dp0desktop\build-web.ps1"
  if errorlevel 1 exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -X utf8 web_entry.py
