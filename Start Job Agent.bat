@echo off
setlocal EnableExtensions
title Job Agent

rem Resolve the repository directory from this file's own location (safe for paths with spaces).
pushd "%~dp0" >nul 2>&1
if errorlevel 1 (
  echo Could not open the Job Agent directory:
  echo   %~dp0
  echo.
  pause
  exit /b 1
)
cd /d "%~dp0"

rem Prefer the project virtual environment, then the Windows Python launcher, then python on PATH.
set "JOB_AGENT_PY="
set "JOB_AGENT_PY_ARGS="
if exist ".venv\Scripts\python.exe" (
  set "JOB_AGENT_PY=.venv\Scripts\python.exe"
)
if not defined JOB_AGENT_PY (
  py -3 --version >nul 2>nul
  if not errorlevel 1 (
    set "JOB_AGENT_PY=py"
    set "JOB_AGENT_PY_ARGS=-3"
  )
)
if not defined JOB_AGENT_PY (
  python --version >nul 2>nul
  if not errorlevel 1 (
    set "JOB_AGENT_PY=python"
  )
)
if not defined JOB_AGENT_PY (
  echo.
  echo Python was not found on this computer.
  echo.
  echo Job Agent needs Python 3.10 or newer with the project requirements installed.
  echo Install Python from https://www.python.org/downloads/ and enable "Add python.exe to PATH",
  echo or create the project virtual environment at .venv in this folder.
  echo.
  popd >nul 2>&1
  pause
  exit /b 1
)

if not exist "scripts\runtime\ui_server.py" (
  echo.
  echo Could not find scripts\runtime\ui_server.py next to this launcher.
  echo Make sure "Start Job Agent.bat" is in the Job Agent repository root.
  echo.
  popd >nul 2>&1
  pause
  exit /b 1
)

echo Starting Job Agent...
echo The local server runs only on this computer. The default browser will open automatically.
echo Press Ctrl+C in this window to stop the server.
echo.
if defined JOB_AGENT_PY_ARGS (
  %JOB_AGENT_PY% %JOB_AGENT_PY_ARGS% -B "scripts\runtime\ui_server.py" %*
) else (
  %JOB_AGENT_PY% -B "scripts\runtime\ui_server.py" %*
)
set "JOB_AGENT_EXIT=%ERRORLEVEL%"

echo.
if not "%JOB_AGENT_EXIT%"=="0" (
  echo Job Agent server exited unexpectedly with status %JOB_AGENT_EXIT%.
  echo Review the message above for details.
) else (
  echo Job Agent server stopped.
)
echo.
popd >nul 2>&1
pause
exit /b %JOB_AGENT_EXIT%
