@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
  set "PY=%CD%\.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

if not defined JOB_AGENT_UI_PORT set "JOB_AGENT_UI_PORT=8765"

powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath '%PY%' -ArgumentList 'scripts/ui/server.py' -WorkingDirectory '%CD%' -WindowStyle Hidden"
timeout /t 2 >nul
start "" "http://127.0.0.1:%JOB_AGENT_UI_PORT%/"
endlocal
