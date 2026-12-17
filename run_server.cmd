@echo off
rem Starts the SentryMesh backend (see backend\serve.py). Options are passed on, e.g. run_server.cmd --port 8001
setlocal DisableDelayedExpansion

set "PY=%~dp0venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" goto no_venv

rem The backend uses flat imports (import db), so it has to run from inside backend\.
pushd "%~dp0backend"
"%PY%" serve.py %*
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%

:no_venv
echo No virtual environment found in "%~dp0"
echo Create it once from that folder:
echo   py -m venv venv
echo   venv\Scripts\python.exe -m pip install -r backend\requirements.txt
exit /b 1
