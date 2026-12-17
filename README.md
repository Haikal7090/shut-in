# SHUT-IN

> *The pumps stopped. The ground didn't.*

[![Live Demo](https://img.shields.io/badge/demo-shut--in.vercel.app-0ea5e9)](https://shut-in.vercel.app)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![MCP Server](https://img.shields.io/badge/MCP-shutin--mcp-purple.svg)](mcp_server/README.md)

An open-source induced-seismicity monitoring platform and deterministic **Model Context Protocol (MCP)** toolkit for hydraulic stimulation. Built on real public stimulation data from the **Utah FORGE Well 16A(78)-32** (April 2022), originally created with Kiro for Kiroween 2026 (category: Frankenstein).

**[Try the live demo -> https://shut-in.vercel.app](https://shut-in.vercel.app)** *(no install or login required)*

---

## Why SHUT-IN exists

Hydraulic stimulation can induce felt earthquakes (Basel 2006, Pohang 2017), and the largest events frequently occur **after shut-in**, once pumping stops and crews assume risk has subsided. The Utah FORGE dataset illustrates this directly: the largest Stage 3 event ($M_w$ 1.26) struck roughly two hours after the pumps shut down.

Software for induced-seismicity replay, geomechanical stress evaluation, and magnitude forecasting is overwhelmingly proprietary. SHUT-IN provides an open, auditable control room and reusable physics-to-MCP architecture for stimulation and completion engineers, seismic-monitoring teams, researchers, and students.

## What it does

SHUT-IN replays 1-second pumping telemetry alongside a 36,641-event microseismic catalogue across 3 stimulation stages as a real-time 3D event cloud:

- **Deterministic physics core (`shutin_core`):** Computes seismic statistics (magnitude of completeness $M_c$, $b$-value), fits fault planes to event clusters, and evaluates slip tendency and $\Delta\text{CFS}$ at the current injection pressure.
- **Unified MCP server (`shutin-mcp`):** Wraps `shutin_core` as read-only stdio MCP tools so AI agents (Claude Code, Claude Desktop, Kiro, or in-app copilots) query verified engineering outputs directly.
- **Anti-hallucination AI copilot ("The Medium"):** Explains live conditions, raises traffic-light alerts, and drafts post-job reports. Every numerical value surfaced by The Medium is read from an MCP tool and carries an explicit tool citation.

### Operating modes

| Mode | What it does |
|---|---|
| **LIVE** | Replays wellhead pressure and injection rate, the growing 3D event cloud, the configurable traffic light, and alerts from The Medium. The **geomechanics layer** (fitted fault planes, slip tendency, $\Delta\text{CFS}$ at current pressure, and literature vs. ISIP-implied $\sigma_{h\min}$) is available in every mode. |
| **FORECAST** | What-if hazard estimation: *"If I pump $X$ more bbl at rate $Y$, what is $P(M \ge m)$?"* using the seismogenic index and Gutenberg-Richter statistics, plus Omori decay after shut-in. |
| **DEBRIEF** | Generates an annotated timeline of key operational moments and traffic-light transitions, plus a Markdown post-job report drafted by The Medium in which every number cites its source MCP tool. |

## Architecture at a glance

```text
Utah FORGE Processed Slices (Parquet, ~1.1 MB)
                    |
                    v
      shutin-core (Deterministic Physics & Geomechanics)
           |                               |
           v                               v
   shutin-api (FastAPI)          shutin-mcp (Stdio MCP Server)
           |                               |
           +------> shutin-agent <---------+
           |        ("The Medium" + Citation Guard + Rule Fallback)
           v
   web/ (React + TypeScript + Vite + Tailwind + Plotly 3D)
```

## Engineering honesty & scientific assumptions

SHUT-IN is built to be transparent about physical uncertainty and AI guardrails:

- **LLMs never produce physics numbers.** Every metric on screen originates from `shutin_core` via an API endpoint or MCP tool, and The Medium cites the exact tool for each value it states.
- **Works completely without an LLM.** Setting `medium.llm_provider: "none"` in `config/app.yaml` (the default) runs the deterministic rule-based fallback only. When an LLM is enabled, any call exceeding `medium.llm_timeout_s` is aborted and falls back immediately; the replay clock never blocks on an LLM.
- **Training thresholds, not regulatory limits.** Traffic-light triggers (`traffic_light` in `config/app.yaml`) are explicitly labeled as training thresholds in the UI.
- **Two $\sigma_{h\min}$ scenarios side by side:** Both the literature gradient (0.752 psi/ft, default) and the ISIP-implied gradient (0.905 psi/ft, from job reports) are exposed because the ~1,300 psi discrepancy between them remains unresolved. Because $S_{H\max}$ magnitude is also uncertain, slip tendency is reported as a band across the $S_{H\max}$ range. Every stress parameter is sourced in `config/stress_state.yaml`.
- **Location quality is visible:** Verified (L2) and low-confidence (Bootstrap) events are visually distinguished; unlocated events are included in statistics only and excluded from 3D rendering; check shots are excluded from all statistics.
- **Clock alignment:** Pumping telemetry is converted from UTC-5. Hour-level offsets are validated against the seismic catalogue during slice generation; minute-level offsets are not independently verified.

## Repository layout

| Path | Contents |
|---|---|
| `core/` | `shutin-core`: ingestion, timeline, replay, seismic statistics, geomechanics (`core/shutin_core/`), Hypothesis & unit tests (`core/tests/`), and slice builder (`core/scripts/`) |
| `mcp_server/` | `shutin-mcp`: stdio MCP server exposing deterministic core functions as read-only tools ([README](mcp_server/README.md)) |
| `agent/` | `shutin-agent`: The Medium (prompting, tool routing, citation verification, rule-based fallback) |
| `api/` | `shutin-api`: FastAPI backend serving core results, OpenAPI schema, and The Medium |
| `web/` | React + TypeScript + Vite + Tailwind CSS + Plotly.js frontend ([README](web/README.md)) |
| `config/` | `app.yaml` (clock offset, traffic light, Medium settings, demo start) and `stress_state.yaml` (sourced stress inputs) |
| `data/` | Pre-built processed demo slices (~1.1 MB) ([README](data/README.md)); raw datasets remain outside the repository |
| `docs/` | Concept notes, local setup guide, Kiro build log, and deployment instructions |
| `.kiro/` | Kiro steering rules (`steering/`), `shut-in-core` spec (`specs/`), automated hooks (`hooks/`), and workspace MCP config (`settings/mcp.json`) |

## Using `shutin-mcp` (Claude Code, Claude Desktop, & Kiro)

The MCP server (`python -m shutin_mcp`, stdio transport) exposes five read-only tools over the processed Utah FORGE slices:

- `get_replay_state`
- `get_seismicity`
- `get_fault_planes`
- `assess_slip`
- `forecast_seismicity`

Because `shutin-mcp` uses standard stdio MCP, any compatible AI client can query the exact same deterministic numbers used inside the web app (for example: *"What is the b-value of the verified Stage 3 events?"*).

Add the following server block to your MCP client configuration (`.mcp.json` for Claude Code, `claude_desktop_config.json` for Claude Desktop, or `.kiro/settings/mcp.json` for Kiro):

```json
{
  "mcpServers": {
    "shutin": {
      "command": "python",
      "args": ["-m", "shutin_mcp"],
      "env": {
        "SHUTIN_DATA_DIR": "data/processed"
      }
    }
  }
}
```

> **Note:** Point `command` to your project virtual environment's `python` executable (or launch your client from the activated `.venv`). For Kiro auto-approval settings, see [`.kiro/settings/mcp.json`](.kiro/settings/mcp.json) and [mcp_server/README.md](mcp_server/README.md).

## Run it locally

New to the project or setting up a fresh machine? Follow the step-by-step walkthrough in [docs/RUN-LOCALLY.md](docs/RUN-LOCALLY.md).

**Prerequisites:** Python 3.11+ and Node.js `^20.19.0 || >=22.12.0` with npm (developed on Node 24 and npm 11). You do not need to download the raw datasets: processed demo slices are already committed in `data/processed/`. Run all commands from the repository root unless noted.

### 1. Install the Python packages

The four workspace packages are installed in editable mode in one command so `pip` resolves internal dependencies locally:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1        # Windows PowerShell
# source .venv/bin/activate       # macOS / Linux
python -m pip install -e "core[dev,ingest]" -e mcp_server -e "agent[dev]" -e "api[dev]"
```

### 2. Start the backend

```powershell
uvicorn shutin_api.main:create_app --factory --port 8000
```

Startup loads all three stages in a few seconds. Verify health at `http://localhost:8000/health` and browse interactive OpenAPI docs at `http://localhost:8000/docs` (exported to `web/openapi.json`).

Relative paths resolve from the repository root by default and can be overridden via environment variables (`api/shutin_api/settings.py`):

| Variable | Default | Meaning |
|---|---|---|
| `SHUTIN_CONFIG_DIR` | `config` | Directory containing `app.yaml` and `stress_state.yaml` |
| `SHUTIN_DATA_DIR` | `data/processed` | Directory containing `stage{N}/` Parquet slices |
| `SHUTIN_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed origins; empty disables CORS, `*` allows any |

### 3. Start the frontend

In a second terminal:

```powershell
cd web
npm install
npm run dev
```

Open `http://localhost:5173`. The app starts on Stage 3, paused at the demo start time, and targets `VITE_API_BASE_URL` (default `http://localhost:8000`; empty string uses same origin). Run `npm run build` to output the static bundle to `web/dist/` or `npm run preview` to inspect it locally. See [web/README.md](web/README.md) for all scripts.

## Run the tests

```powershell
python -m pytest core/tests api/tests agent/tests
npm --prefix web run test
npm --prefix web run typecheck
npm --prefix web run check:types
```

- Core property-based tests run under the Hypothesis `shutin` profile (100 examples per property). Tests marked `data` read `data/processed/` and skip cleanly if slices are absent.
- `check:types` enforces strict parity between `core/shutin_core/schemas.py`, `web/openapi.json`, and `web/src/types/api.d.ts`. Never edit generated type files by hand; regenerate them with `npm --prefix web run gen:types`.

## Rebuild demo slices from raw data (optional)

Demo slices are already committed in `data/processed/`. To rebuild them from scratch, download **GDR 1379** and **GDR 1558** (see [Dataset credits](#dataset-credits)) and extract them **outside** the repository:

```powershell
python core/scripts/build_demo_slices.py --raw-dir /path/to/Dataset/_extracted
```

You can also set `SHUTIN_RAW_DIR` instead of `--raw-dir` (otherwise the script checks `../Dataset/_extracted`). Useful flags:

- `--out-dir PATH` (default `data/processed`) and `--config PATH` (default `config/app.yaml`)
- `--stages 1 2 3` to rebuild a subset of stages
- `--fpa N=PATH` and `--catalogue N=PATH` to override stage input paths
- `--survey PATH` for a GDR 1283 directional survey, or `--no-survey` for the check-shot fallback trajectory (used by the committed slices)

The builder writes `telemetry.parquet`, `events.parquet`, `trajectory.parquet`, and `manifest.json` per stage. It exits with code `3` if clock alignment validation fails and code `4` if total slice size exceeds 20 MB. Run `python core/scripts/build_demo_slices.py --help` or see [data/README.md](data/README.md) for schema details.

## Spec-first development with Kiro

Everything Kiro reads or runs is committed under [`.kiro/`](.kiro/):

- **Steering (`.kiro/steering/`, 4 files):** `product.md`, `tech.md`, `domain-physics.md`, and `design-system.md` define standing rules across sessions (data contracts, no-LLM-math invariant, UTC timestamps, explicit units, sourced stress states, and UI tokens).
- **Spec (`.kiro/specs/shut-in-core/`):** `requirements.md` (12 requirements), `design.md` (architecture, Pydantic contracts, API/MCP schemas, and 23 numbered correctness properties), and `tasks.md` (29 top-level tasks completed across P1 LIVE/geomechanics, P2 FORECAST, and P3 DEBRIEF).
- **Property-based testing:** Correctness properties in `design.md` map directly to Hypothesis tests in `core/tests/` and `agent/tests/` (covering slip-band bounds, forecast formulas, forecast monotonicity, and report citation provenance) using valid physical ranges from `domain-physics.md`.
- **Save-triggered hooks (`.kiro/hooks/`):** `physics-pbt-guard` executes core tests on changes to `core/shutin_core/**`; `openapi-types-sync` keeps `web/openapi.json` and TypeScript definitions synchronized with Pydantic schemas; `no-llm-math-guard` checks agent and MCP code for ungrounded numbers and runs citation tests.
- **Evidence & notes:** See [docs/KIRO-LOG.md](docs/KIRO-LOG.md) for build evidence and [docs/KIRO-SETUP.md](docs/KIRO-SETUP.md) (in Indonesian) for workflow setup notes.

## Deploy

The live demo at [https://shut-in.vercel.app](https://shut-in.vercel.app) serves the static frontend from `web/` (configured via `VITE_API_BASE_URL`; see `web/.env.example`) against the containerized FastAPI backend built from `api/Dockerfile` with `SHUTIN_CORS_ORIGINS` set to the frontend origin. Full deployment steps live in [docs/deploy.md](docs/deploy.md).

## Roadmap & contributing

Planned open-source milestones:

- Package and publish `shutin-core` and `shutin-mcp` to PyPI as standalone libraries decoupled from the web UI.
- Generalize ingestion adapters so researchers can load public microseismic catalogues beyond Utah FORGE.
- Expand geophysical benchmark tests and contributor documentation.

Issues, bug reports, benchmark datasets, and pull requests are welcome. Please run the test suite (`pytest` and `npm --prefix web run check:types`) before opening a PR.

## Dataset credits

SHUT-IN replays two public datasets from the U.S. DOE Geothermal Data Repository (GDR), both published under Creative Commons Attribution (CC-BY) licenses:

| Dataset | Used for | Citation |
|---|---|---|
| **GDR 1379**, Utah FORGE: Well 16A(78)-32 Stimulation Data (April 2022) | Liberty Oilfield Services `.FPA` pumping telemetry (Stages 1-3); Stage 1 job summary (ISIP-implied $\sigma_{h\min}$ scenario) | McLennan, J. (2022). Energy and Geoscience Institute at the University of Utah. <https://gdr.openei.org/submissions/1379>, doi:[10.15121/1871203](https://doi.org/10.15121/1871203) |
| **GDR 1558**, Utah FORGE: Microseismic Event Catalogues from the Well 16A(78)-32 Stimulation in April 2022 | Final GES microseismic catalogue (one file per stage) | Dyer, B., Karvounis, D. & Bethmann, F., Geo-Energie Suisse (2023). University of Utah Seismograph Stations. <https://gdr.openei.org/submissions/1558> |

Stress-state parameters are sourced from Brisson, S., & Lecampion, B. (2026), *Modeling Utah FORGE 2022 EGS Hydraulic Stimulations: Tensile Hydraulic Fractures versus Fluid-Induced Dilatant Shear Ruptures*, [arXiv:2604.17990](https://arxiv.org/abs/2604.17990) (CC BY 4.0), Sec. 2.2. Full provenance and verification levels are documented in `config/stress_state.yaml`.

## License

Source code is released under the [MIT License](LICENSE). The Utah FORGE datasets remain under their respective CC-BY licenses; please credit the original authors when reusing the processed slices.