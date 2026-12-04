# SHUT-IN

> *The pumps stopped. The ground didn't.*

Induced-seismicity copilot for hydraulic stimulation, built with Kiro for Kiroween 2026
(category: Frankenstein).

## What SHUT-IN is

SHUT-IN is a hydraulic-stimulation control room that listens to the earth. It replays real data
from the Utah FORGE well 16A(78)-32 stimulation (April 2022, 3 stages): 1-second pumping
telemetry and a 36,641-event microseismic catalogue shown as a 3D cloud that grows with the
replay clock.

- A deterministic physics core (`shutin_core`) computes the seismic statistics (magnitude of
  completeness, b-value), fits fault planes to event clusters, and evaluates slip tendency and
  ΔCFS at the current injection pressure.
- A configurable traffic light tracks the largest recent magnitude.
- An AI copilot, **The Medium**, explains the results to operators, raises alerts and answers
  questions. It reads every number from the core through MCP tools and cites the tool it used.

Why it matters: hydraulic stimulation can induce earthquakes (Basel 2006, Pohang 2017), and the
largest events often come after shut-in, when operators feel safe. The FORGE data shows this:
the largest Stage 3 event (Mw 1.26) occurred about 2 hours after the pumps stopped.

SHUT-IN has three modes, all implemented:

| Mode | What it does |
|---|---|
| **LIVE** | Replays pressure and rate, the growing 3D event cloud, the traffic light and The Medium's alerts. The **geomechanics layer** (fitted fault planes, slip tendency and ΔCFS at the current pressure, literature vs ISIP-implied σhmin) is shown in every mode. |
| **FORECAST** | What-if: "if I pump X more bbl at rate Y, what is P(M ≥ m)?" using the seismogenic index and Gutenberg–Richter, plus Omori decay after shut-in. |
| **DEBRIEF** | An annotated timeline of key moments and traffic-light changes, and a post-job report drafted by The Medium in which every number cites its tool (Markdown download). |

It is meant for stimulation and completion engineers, seismic-monitoring staff (operations and
training), and regulators or stakeholders who need a clear post-job account.

### Honesty notes

- **LLMs never produce physics numbers.** Every number on screen comes from `shutin_core`
  through an API endpoint or an MCP tool, and The Medium cites the tool for each value it states.
- **The Medium works without an LLM.** `medium.llm_provider: "none"` in `config/app.yaml` (the
  current setting) runs the rule-based fallback only. When an LLM provider is configured, a call
  that exceeds `medium.llm_timeout_s` is abandoned and the fallback posts the alert. The replay
  never waits for The Medium.
- **Traffic-light thresholds are training settings, not regulatory limits** (`traffic_light` in
  `config/app.yaml`). The UI labels them "training thresholds".
- **Two σhmin scenarios are shown side by side:** the literature value (0.752 psi/ft, the
  default) and the ISIP-implied value (0.905 psi/ft, from the job reports). The cause of the
  roughly 1,300 psi gap between them is unresolved, so the UI lets you switch. SHmax magnitude is
  uncertain too, so slip tendency is reported as a band over the SHmax range. Every stress value
  carries its source in `config/stress_state.yaml`.
- **Location quality is visible:** verified (L2) events and low-confidence (Bootstrap) events
  look different; unlocated events are used for statistics only and never drawn in 3D; check
  shots are excluded from all statistics.
- **Clock alignment:** the pumping clock is converted from UTC−5. The hour-level offset is
  checked against the catalogue when the slices are built. The minute-level offset is not
  verified.

## Repository layout

| Path | Contents |
|---|---|
| `.kiro/` | Kiro steering (`steering/`), `shut-in-core` spec (`specs/`: requirements, design, tasks, PBT metadata), agent hooks (`hooks/`), and workspace MCP config (`settings/mcp.json`) |
| `core/` | `shutin-core`: ingest, timeline, replay, seismic statistics, geomechanics (`core/shutin_core/`), tests (`core/tests/`), slice builder (`core/scripts/`) |
| `api/` | `shutin-api`: FastAPI app serving core results and The Medium |
| `mcp_server/` | `shutin-mcp`: MCP server wrapping core functions as tools ([README](mcp_server/README.md)) |
| `agent/` | `shutin-agent`: The Medium (prompt, tool routing, citation checks, rule-based fallback) |
| `web/` | React + TypeScript + Vite + Tailwind CSS + Plotly.js frontend ([README](web/README.md)) |
| `config/` | `app.yaml` (clock offset, traffic light, Medium, demo start) and `stress_state.yaml` (every value sourced) |
| `data/` | Processed demo slices only, about 1.1 MB ([README](data/README.md)); raw data stays outside the repository |
| `docs/` | Concept, Kiro setup notes and deployment guide |

## Run it locally
New to the project or on a fresh machine? Follow the step-by-step guide in
[docs/RUN-LOCALLY.md](docs/RUN-LOCALLY.md). The short version is below.


You need Python 3.11 or newer and Node.js `^20.19.0 || >=22.12.0` with npm (developed on
Node 24 and npm 11). You do not need the raw data: the processed demo slices in
`data/processed/` are committed. All commands run from the repository root unless noted.

### Install the Python packages

The SHUT-IN packages are not on PyPI. Install all four from the repository in one command, so
pip resolves their dependencies on each other locally:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1        # Windows PowerShell
# source .venv/bin/activate       # macOS / Linux
python -m pip install -e "core[dev,ingest]" -e mcp_server -e "agent[dev]" -e "api[dev]"
```

### Run the backend

```powershell
uvicorn shutin_api.main:create_app --factory --port 8000
```

Startup loads all three stages (a few seconds). `http://localhost:8000/health` then answers
`ok` with the loaded stages, and FastAPI's interactive docs are at `http://localhost:8000/docs`.
The routes are also listed in `web/openapi.json`.

With the editable install, relative paths resolve against the repository root, so the defaults
work from any directory. Override them with environment variables
(`api/shutin_api/settings.py`):

| Variable | Default | Meaning |
|---|---|---|
| `SHUTIN_CONFIG_DIR` | `config` | Directory with `app.yaml` and `stress_state.yaml` |
| `SHUTIN_DATA_DIR` | `data/processed` | Directory with the `stage{N}/` slices |
| `SHUTIN_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated browser origins; empty disables cross-origin access, `*` allows any |

### Run the frontend

In a second terminal:

```powershell
cd web
npm install
npm run dev
```

Open `http://localhost:5173`. The app opens on Stage 3, paused at the demo start. It calls the
API at `VITE_API_BASE_URL` (default `http://localhost:8000`; an empty string means same
origin). `npm run build` writes the static site to `web/dist/`, and `npm run preview` serves it.
See [web/README.md](web/README.md) for every script.

## Rebuild the demo slices from raw data

This step is optional; the slices are already in `data/processed/`. To rebuild them, download
GDR 1379 and GDR 1558 (links under [Dataset credits](#dataset-credits)) and extract them
**outside** the repository. Raw data is never committed. Then, with `core[ingest]` installed:

```powershell
python core/scripts/build_demo_slices.py --raw-dir D:\path\to\Dataset\_extracted
```

Instead of `--raw-dir` you can set `SHUTIN_RAW_DIR`. Without either, the script looks in
`../Dataset/_extracted` next to the repository. The stage files are found by name inside the raw
directory. Other options:

- `--out-dir PATH` (default `data/processed`) and `--config PATH` (default `config/app.yaml`);
- `--stages 1 2 3` to build a subset;
- `--fpa N=PATH` and `--catalogue N=PATH` to point stage N at specific files;
- `--survey PATH` for a GDR 1283 directional survey, or `--no-survey` for the check-shot
  fallback trajectory (the committed slices use the fallback).

The script writes `stage{1,2,3}/` with `telemetry.parquet`, `events.parquet`,
`trajectory.parquet` and `manifest.json`. Before writing, it checks the clock alignment of each
stage and exits with code 3 if the configured offset fails. It exits with code 4 if the slices
would reach 20 MB. `python core/scripts/build_demo_slices.py --help` lists every option, and
[data/README.md](data/README.md) describes the files and columns.

## Run the tests

```powershell
python -m pytest core/tests api/tests agent/tests
npm --prefix web run test
npm --prefix web run typecheck
npm --prefix web run check:types
```

- The core suite runs its Hypothesis property tests with the `shutin` profile (100 examples
  each). Core tests marked `data` read `data/processed/` and are skipped when no slices are
  present.
- `check:types` fails when `web/openapi.json` or `web/src/types/api.d.ts` no longer matches the
  Pydantic models in `core/shutin_core/schemas.py`. Regenerate both with
  `npm --prefix web run gen:types` and commit them; never edit them by hand.

## How we used Kiro
The project was built spec-first in Kiro, and everything Kiro reads or runs is committed in
[`.kiro/`](.kiro/) at the repository root.
- **Steering (`.kiro/steering/`, 4 files).** `product.md`, `tech.md`, `domain-physics.md` and
  `design-system.md` hold the standing rules Kiro follows in every session: the data contracts,
  the "LLMs never produce physics numbers" rule, UTC as canonical time, explicit field units, the
  sourced stress state with its two σhmin scenarios, valid ranges, and the visual design tokens.
- **Spec (`.kiro/specs/shut-in-core/`).** `requirements.md` (12 requirements), `design.md`
  (architecture, Pydantic contracts, API and MCP tools, and 23 numbered correctness properties)
  and `tasks.md` (29 top-level tasks, all ticked: P1 LIVE and geomechanics, then the P2 FORECAST
  and P3 DEBRIEF stretch work, started only after the P1 checkpoint passed).
- **Property-based testing.** The correctness properties in `design.md` became Hypothesis tests in
  `core/tests/` and `agent/tests/` (for example slip-band, forecast formulas, forecast
  monotonicity and report provenance). Valid ranges from `domain-physics.md`
  are used as the Hypothesis strategies.
- **Hooks (`.kiro/hooks/`, 3 hooks, each on file save).**
  `physics-pbt-guard` runs the core test suite when `core/shutin_core/**` changes;
  `openapi-types-sync` regenerates `web/openapi.json` and the TypeScript types when
  `schemas.py` or an API route changes, so the types are never hand-written;
  `no-llm-math-guard` checks that agent and MCP code adds no hardcoded or computed physics
  numbers and runs the citation tests.
- **MCP (`.kiro/settings/mcp.json`).** One server, `shutin-mcp`, wraps `shutin_core` as tools
  (`get_replay_state`, `get_seismicity`, `get_fault_planes`, `assess_slip`,
  `forecast_seismicity`). Kiro used it during development to query the real FORGE slices, and The
  Medium calls the same server inside the app, so both read identical numbers.
- **Log.** [docs/KIRO-LOG.md](docs/KIRO-LOG.md) lists the evidence (timeline, task runs, property tests).
- **Setup notes.** [docs/KIRO-SETUP.md](docs/KIRO-SETUP.md) (in Indonesian) records the intended
  workflow: review requirements against steering, generate the design, then generate and run tasks.

## Register the MCP server in Kiro

The MCP server (`python -m shutin_mcp`, stdio) exposes `get_replay_state`, `get_seismicity`,
`get_fault_planes`, `assess_slip` and the P2 what-if `forecast_seismicity` over the processed
slices. The same server answers The Medium
inside the app, so Kiro can query the real FORGE data while you develop (for example, "what is
the b-value of the verified Stage 3 events?").

Create `.kiro/settings/mcp.json` with this content (it is the snippet from
[mcp_server/README.md](mcp_server/README.md)):

```json
{
  "mcpServers": {
    "shutin": {
      "command": "python",
      "args": ["-m", "shutin_mcp"],
      "env": { "SHUTIN_DATA_DIR": "data/processed" },
      "disabled": false,
      "autoApprove": [
        "get_replay_state",
        "get_seismicity",
        "get_fault_planes",
        "assess_slip",
        "forecast_seismicity"
      ]
    }
  }
}
```

`python` must be the project venv's interpreter: start Kiro from the activated `.venv`, or set
`command` to the venv's absolute `python` path. All five tools are read-only.

## Deploy

The public demo needs no install and no login. The backend runs as a container built from
`api/Dockerfile` on a free-tier container host, and the frontend is the static build of `web/`
with `VITE_API_BASE_URL` pointing at the backend (see `web/.env.example`). Set
`SHUTIN_CORS_ORIGINS` on the backend to the frontend's origin. Step-by-step instructions are in
[docs/deploy.md](docs/deploy.md).

## Dataset credits

SHUT-IN replays two public datasets from the DOE Geothermal Data Repository (GDR), both published
under a Creative Commons Attribution (CC-BY) license:

| Dataset | Used for | Citation |
|---|---|---|
| **GDR 1379**, Utah FORGE: Well 16A(78)-32 Stimulation Data (April, 2022) | Liberty Oilfield Services `.FPA` pumping telemetry, Stages 1–3; Stage 1 job summary (ISIP-implied σhmin scenario) | McLennan, J. (2022). Energy and Geoscience Institute at the University of Utah. <https://gdr.openei.org/submissions/1379>, doi:[10.15121/1871203](https://doi.org/10.15121/1871203) |
| **GDR 1558**, Utah FORGE: Microseismic Event Catalogues from the Well 16A(78)-32 Stimulation in April, 2022 | Final GES microseismic catalogue, one file per stage | Dyer, B., Karvounis, D. & Bethmann, F., Geo-Energie Suisse (2023). University of Utah Seismograph Stations. <https://gdr.openei.org/submissions/1558> |

Stress values come from Brisson, S., & Lecampion, B. (2026). *Modeling Utah FORGE 2022 EGS
Hydraulic Stimulations: Tensile Hydraulic Fractures versus Fluid-Induced Dilatant Shear
Ruptures.* [arXiv:2604.17990](https://arxiv.org/abs/2604.17990) (CC BY 4.0), Sec. 2.2. The
`sources:` block of `config/stress_state.yaml` lists every source with its verification level.

## License

The code is released under the [MIT License](LICENSE). The datasets above remain under their
CC-BY licenses; credit their authors when you reuse the demo slices.
