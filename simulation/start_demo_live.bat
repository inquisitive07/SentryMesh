@echo off
rem SentryMesh live demo: broker, backend, dashboard, sim.serve, correlator, 3D viewer and the node_01 bridge,
rem each in its own cmd window. Run from anywhere:
rem   simulation\start_demo_live.bat              bridge --udp 5005 (real ESP32 over Wi-Fi, default)
rem   simulation\start_demo_live.bat --fake       + fake_udp_node.py (rehearsal, no ESP32): loops background noise
rem                                               takes; in its window press w/d/c/v (walk/dig/cut/vehicle), n = quiet
rem   simulation\start_demo_live.bat --tcp        bridge --tcp 5005 (plan B; with --fake the fake node uses TCP too)
rem   simulation\start_demo_live.bat --usb COM12  bridge --port COM12 (USB fallback; not with --fake)
rem Needs: venv in the repo root, npm install done in frontend and simulation\viewer, viewer\.env.local with the token.
rem Stop: Ctrl+C in the bridge window first (node_01 goes offline), then close the windows.
setlocal
set "MODE=udp"
set "FAKE=0"
set "COM="
set "LPORT=5005"
:args
if "%~1"=="" goto run
if /i "%~1"=="--fake" ( set "FAKE=1" & shift & goto args )
if /i "%~1"=="--tcp" ( set "MODE=tcp" & shift & goto args )
if /i "%~1"=="--usb" ( set "MODE=usb" & set "COM=%~2" & shift & shift & goto args )
echo Unknown option %1. Use --fake, --tcp, --usb COMx.
exit /b 1

:run
if "%MODE%"=="usb" if "%COM%"=="" ( echo --usb needs a port, e.g. --usb COM12 & exit /b 1 )
if "%MODE%"=="usb" if "%FAKE%"=="1" ( echo --fake works with UDP or TCP, not --usb & exit /b 1 )
if "%MODE%"=="udp" set "BRIDGE=--udp %LPORT%"
if "%MODE%"=="tcp" set "BRIDGE=--tcp %LPORT%"
if "%MODE%"=="usb" set "BRIDGE=--port %COM%"
set "FAKEOPT="
if "%MODE%"=="tcp" set "FAKEOPT=--tcp"
rem fake node: the recordings' piezo was not ground-coupled and the noise takes hold handling knocks that the
rem piezo footstep rule reads as steps (R1 noise_02 at ~19 s), so the rule is off when replaying them
set "BRIDGEOPT="
if "%FAKE%"=="1" set "BRIDGEOPT=--no-footstep-rule"

cd /d "%~dp0.."
start "1 broker (1883 + ws 9001)" cmd /k "venv\Scripts\activate && amqtt -c simulation\amqtt.yaml"
timeout /t 3 /nobreak >nul
start "2 backend" cmd /k "venv\Scripts\activate && cd backend && uvicorn app:app --reload"
start "3 dashboard" cmd /k "cd frontend && npm run dev"
start "4 sim.serve" cmd /k "venv\Scripts\activate && cd simulation && python -m sim.serve"
timeout /t 2 /nobreak >nul
start "5 correlator" cmd /k "venv\Scripts\activate && cd simulation && python -m correlator.run"
start "6 viewer" cmd /k "cd simulation\viewer && npm run dev"
start "7 bridge node_01 (%BRIDGE%)" cmd /k "venv\Scripts\activate && cd ml && python live_mic_bridge.py %BRIDGE% %BRIDGEOPT%"
if "%FAKE%"=="1" (
  rem give the bridge time to load the models; background noise first (also for its 3 s calibration)
  timeout /t 10 /nobreak >nul
  start "8 fake node (%MODE%) - keys w d c v n" cmd /k "venv\Scripts\activate && cd ml && python fake_udp_node.py --port %LPORT% %FAKEOPT%"
)
timeout /t 8 /nobreak >nul
start "" http://localhost:5174
start "" http://localhost:5173
echo Live demo started (bridge %BRIDGE%, fake node %FAKE%). Ctrl+C the bridge first, then close the windows.
