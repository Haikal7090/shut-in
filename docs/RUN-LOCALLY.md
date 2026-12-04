# Run SHUT-IN on a fresh machine

This guide takes you from an empty computer to the running app. It needs no login, no API key and
no raw data: the processed demo slices (about 1 MB) are in the repository. Time: about 10 minutes.

You will run two programs side by side: the **backend** (Python, port 8000) and the **frontend**
(Node, port 5173). Open the frontend in your browser.

## 1. Install the prerequisites

| Tool | Version | Get it |
|---|---|---|
| Git | any recent | https://git-scm.com/downloads |
| Python | 3.11 or newer | https://www.python.org/downloads/ (on Windows tick **Add python.exe to PATH**) |
| Node.js (includes npm) | `^20.19.0` or `>=22.12.0` | https://nodejs.org/ (LTS) |

Check them in a new terminal:

```sh
git --version
python --version      # macOS / Linux: python3 --version
node --version
npm --version
```

## 2. Get the code

```sh
git clone https://github.com/Haikal7090/shut-in.git
cd shut-in
```

All following commands run from this `shut-in` folder unless a step says otherwise.

## 3. Start the backend (terminal 1)

**Windows (PowerShell)**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e "core[dev,ingest]" -e mcp_server -e "agent[dev]" -e "api[dev]"
uvicorn shutin_api.main:create_app --factory --port 8000
```

**macOS / Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e "core[dev,ingest]" -e mcp_server -e "agent[dev]" -e "api[dev]"
uvicorn shutin_api.main:create_app --factory --port 8000
```

Wait a few seconds while the three stages load. Then open http://localhost:8000/health. It should
show:

```json
{"status":"ok","stages":[1,2,3]}
```

Leave this terminal running. (API docs: http://localhost:8000/docs.)

## 4. Start the frontend (terminal 2)

Open a **second** terminal in the `shut-in` folder:

```sh
cd web
npm install
npm run dev
```

Open **http://localhost:5173** in your browser. The app opens on Stage 3, paused at the demo
start. It talks to the backend at `http://localhost:8000` by default.

## 5. What to try

1. Press play on the replay controls and raise the speed (1× to 600×). The 3D event cloud grows
   with the clock, and the pressure, rate and event-rate charts follow. Drag the 3D view to rotate
   it.
2. Watch the traffic light and The Medium panel on the right. The Medium states every number with
   the tool that produced it. The traffic-light thresholds are training settings, not regulatory
   limits.
3. In the geomechanics panel, compare slip tendency under the literature and ISIP-implied σhmin
   scenarios. Slip tendency is shown as a band over the SHmax range.
4. Open the **FORECAST** tab and try a what-if (volume and rate). It shows the seismogenic index,
   P(M ≥ m) and Omori decay after shut-in.
5. Open the **DEBRIEF** tab, read the annotated timeline, and press **Draft report**. Every number
   in the report cites its tool. You can download it as Markdown.
6. Switch between Stage 1, 2 and 3 in the top bar. Open **Data provenance** to see the dataset
   credits.

The Medium runs on its rule-based fallback by default (`medium.llm_provider: "none"` in
`config/app.yaml`), so no LLM key is needed.

## 6. Run the tests (optional)

With the Python virtual environment active, from the repository root:

```sh
python -m pytest core api agent -q          # 205 tests
npm --prefix web run test                    # 271 tests
npm --prefix web run check:types             # generated types match the Pydantic models
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Activate.ps1 cannot be loaded` (PowerShell) | Run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`, then activate again. It affects only that terminal. |
| `python` opens the Microsoft Store (Windows) | Install Python from python.org, then open a new terminal. Or use `py -3.11` in place of `python`. |
| `pip` fails with `CERTIFICATE_VERIFY_FAILED` | Your network or antivirus is inspecting HTTPS. Install your organisation's root certificate, or try another network. Do not turn certificate checking off. |
| `EBADENGINE` or Vite refuses to start | Node is too old. Install Node 20.19 or newer (22 LTS is fine). |
| The page loads but shows a loading or error message | The backend is not running. Check http://localhost:8000/health in terminal 1's browser tab, then reload. |
| Port 8000 or 5173 is in use | Stop the other program, or start the backend with `--port 8001` and the frontend with `VITE_API_BASE_URL=http://localhost:8001` (PowerShell: `$env:VITE_API_BASE_URL="http://localhost:8001"` before `npm run dev`). |
| Browser console shows CORS errors | The frontend must run on `localhost:5173` or `127.0.0.1:5173`. For another origin, set `SHUTIN_CORS_ORIGINS` before starting the backend. |

More detail: [README.md](../README.md) (all environment variables), [web/README.md](../web/README.md)
(frontend scripts) and [deploy.md](deploy.md) (hosting).

## Data credit

DOE GDR submissions 1379 and 1558 (Dyer, Karvounis & Bethmann, Geo-Energie Suisse), CC-BY. Field
stress values come from Brisson & Lecampion (2026), arXiv:2604.17990, Sec. 2.2.
