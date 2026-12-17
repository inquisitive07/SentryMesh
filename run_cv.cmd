@echo off
rem Camera monitoring that sends alerts to the backend.
rem   run_cv.cmd [movement_analysis options]      e.g. run_cv.cmd --recalibrate --mode both
rem   run_cv.cmd check [--send-test]              test the connection only
rem Settings, first one found wins: terminal variables, cv\.env, backend\.env
setlocal DisableDelayedExpansion

set "PY=%~dp0venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" goto no_venv

call :load "%~dp0cv\.env"
call :load "%~dp0backend\.env"
if not defined SENTRYMESH_BACKEND_URL set "SENTRYMESH_BACKEND_URL=http://127.0.0.1:8000"
if not defined SENTRYMESH_API_KEY echo WARNING: no API key found. It only works with a backend on this computer that has no key.
echo Backend: %SENTRYMESH_BACKEND_URL%

if /i "%~1"=="check" goto check
"%PY%" "%~dp0cv\movement_analysis.py" %*
exit /b %ERRORLEVEL%

:check
set "REST="
:collect
rem shift /1 leaves %%0 alone, so %%~dp0 still means this folder.
shift /1
if "%~1"=="" goto run_check
set "REST=%REST% %1"
goto collect

:run_check
"%PY%" "%~dp0cv\check_link.py" %REST%
exit /b %ERRORLEVEL%

rem %%~B removes quotes around a value. A variable that is already set is kept.
:load
if not exist "%~1" exit /b 0
for /f "usebackq tokens=1,* delims==" %%A in ("%~1") do if /i "%%A"=="SENTRYMESH_API_KEY" if not defined SENTRYMESH_API_KEY set "SENTRYMESH_API_KEY=%%~B"
for /f "usebackq tokens=1,* delims==" %%A in ("%~1") do if /i "%%A"=="SENTRYMESH_BACKEND_URL" if not defined SENTRYMESH_BACKEND_URL set "SENTRYMESH_BACKEND_URL=%%~B"
exit /b 0

:no_venv
echo No virtual environment found in "%~dp0"
echo See cv\INTEGRATION.md for the one-time setup.
exit /b 1
