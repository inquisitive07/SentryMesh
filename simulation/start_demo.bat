@echo off
rem SentryMesh demo: opens each process in its own cmd window. Run from anywhere: simulation\start_demo.bat
rem Needs: venv in the repo root, npm install done in frontend and simulation\viewer, viewer\.env.local with the token.
cd /d "%~dp0.."
start "1 broker (1883 + ws 9001)" cmd /k "venv\Scripts\activate && amqtt -c simulation\amqtt.yaml"
timeout /t 3 /nobreak >nul
start "2 backend" cmd /k "venv\Scripts\activate && cd backend && uvicorn app:app --reload"
start "3 dashboard" cmd /k "cd frontend && npm run dev"
start "4 sim.serve" cmd /k "venv\Scripts\activate && cd simulation && python -m sim.serve"
timeout /t 2 /nobreak >nul
start "5 correlator" cmd /k "venv\Scripts\activate && cd simulation && python -m correlator.run"
start "6 viewer" cmd /k "cd simulation\viewer && npm run dev"
timeout /t 8 /nobreak >nul
start "" http://localhost:5174
start "" http://localhost:5173
echo Demo started. Close the six cmd windows to stop.
