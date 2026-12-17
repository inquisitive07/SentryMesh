# Connecting the CV camera to the SentryMesh backend

Run all commands in **PowerShell** from the project folder (`C:\sentrymesh`).
The camera still works on its own: `venv\Scripts\python.exe cv\movement_analysis.py --source 0` sends nothing.

## One laptop (do this first)

One-time setup, only if something is missing:

```powershell
py -m venv venv                  # skip if the venv folder already exists
.\venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

The camera also needs its usual packages (ultralytics, opencv-python, openvino) in the same venv.

1. **Window 1, backend:** `.\run_server.cmd`
   The first run creates `backend\.env` with a random API key. Later runs reuse it.
2. **Window 2, connection test:** `.\run_cv.cmd check`, then `.\run_cv.cmd check --send-test`
3. **Window 2, camera:** `.\run_cv.cmd --recalibrate --mode both` the first time, `.\run_cv.cmd` afterwards.
4. **Window 3, dashboard:** `cd frontend`, then `npm run dev`, and open http://localhost:5173

A test alert is stored like any other CV alert, so it shows on the dashboard and counts as a CV breach.

Sensor (MQTT) alerts still need the MQTT broker on port 1883, as before. Without it the backend prints
"could not reach the broker" and keeps retrying; camera alerts work anyway.

## Two laptops (later)

**Laptop 2 (backend)**

1. Make sure the Wi-Fi is a Private network: `Get-NetConnectionProfile`
2. Once, in PowerShell **as Administrator**:
   ```powershell
   New-NetFirewallRule -DisplayName "SentryMesh 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
   ```
3. `.\run_server.cmd` and note the "From another laptop" address. If it looks wrong (VPN, virtual
   adapters), use the Wi-Fi IPv4 address from `ipconfig`.

**Laptop 1 (camera)**

1. Create the file: `notepad cv\.env` with these three lines (keep the comment as the first line):
   ```
   # SentryMesh camera settings. Secret: never commit this file.
   SENTRYMESH_BACKEND_URL=http://<laptop2-ip>:8000
   SENTRYMESH_API_KEY=<the value from backend\.env on laptop 2>
   ```
   Copy the key privately (for example on a USB stick), not in a chat or screenshot.
2. `.\run_cv.cmd check`, then `.\run_cv.cmd`

## Which settings win

A variable set in the terminal, then `cv\.env`, then `backend\.env`. The default address is
`http://127.0.0.1:8000`. If an old value seems stuck, close the window and open a new one.
To go back to one laptop, delete `cv\.env`.

## If the check fails

| Message | What to do |
|---|---|
| Cannot connect | Start the backend; check the port |
| No answer within 3s | Check the IP, same Wi-Fi, firewall rule, Private network |
| Wrong API key / none was sent | Copy the key again |
| Backend has no API key | Start it with `run_server.cmd`, not plain `uvicorn` |

## Good to know

- Alerts raised while the backend is unreachable are saved in `cv\logs\unsent_alerts.jsonl` and sent later.
- The key protects sending camera alerts. Viewing events and snapshots needs no key, so use a trusted network.
- Traffic is plain HTTP, so the key is not encrypted on the network. This is a prototype setup.
- To change the key, delete its line in `backend\.env`, restart the server and update `cv\.env`.

## Camera verification of sensor alerts

The backend uses camera alerts to visually verify sensor (node) alerts. Nothing changes in what the camera sends;
the rules live in `backend\fusion.py` (details: `backend\README_STARTER.md`, "Camera verification").

- `backend\camera_map.json` says which nodes each camera sees, e.g. `{"cam_01": {"covers": ["node_01"]}}`.
  Keep the camera's `node_id` (`cam_01`) in step with this file, and restart the backend after editing it.
- A sensor alert and a camera alert are linked when the camera covers the node, both reach the backend within
  ±10 s of each other (either order), and the class fits the camera reason:
  walk/run <- any camera alert; climbing/cutting <- only reasons containing "climb"
  (`CLIMBING WALL`, `APPEARED IN LANDING STRIP (possible wall climb)`); digging and vehicles never.
- Only a linked sensor alert shows "Visually verified" on the dashboard, with the camera, time and reason as
  evidence. The camera alert lists the sensor alerts it verified (`linked_event_ids`).
- Linking uses the backend receive time, so a camera alert replayed from the spool long after it happened will not
  verify a sensor alert.
- `verified` in the camera's own payload stays `false`; camera alerts show as "CV Camera detection".
