@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)
start "" http://127.0.0.1:8765/
"%PY%" scripts\ui\server.py
