@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
  set "PY=%CD%\.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

if not defined JOB_AGENT_UI_PORT set "JOB_AGENT_UI_PORT=8765"

rem Stop a stale UI server first so the browser cannot hit an old build.
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*scripts/ui/server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
powershell -NoProfile -Command "Start-Sleep -Seconds 2"

powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath '%PY%' -ArgumentList 'scripts/ui/server.py' -WorkingDirectory '%CD%' -WindowStyle Hidden"
powershell -NoProfile -Command "Start-Sleep -Seconds 2"
start "" "http://127.0.0.1:%JOB_AGENT_UI_PORT%/"
endlocal
