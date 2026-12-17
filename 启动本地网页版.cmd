@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Please run setup.ps1 first.
  pause
  exit /b 1
)
if not exist "desktop\Fitness.exe" (
  powershell.exe -NoProfile -File "%~dp0backend\windows\build.ps1"
  if errorlevel 1 exit /b 1
)
if not exist "desktop\web\index.html" (
  powershell.exe -NoProfile -File "%~dp0backend\windows\build-web.ps1"
  if errorlevel 1 exit /b 1
)
cd /d "%~dp0backend"
start "" "..\.venv\Scripts\pythonw.exe" -X utf8 -m windows.web_entry
