---
inclusion: always
---

# Tech stack and architecture rules

## Stack
- **Core:** Python 3.11+, package `shutin_core` (pure functions, no I/O inside physics/stats code).
  numpy, pandas, scipy. Tests: pytest + **Hypothesis** (property-based testing).
- **API:** FastAPI. Pre-processed replay data is served as compact JSON/Parquet slices.
- **MCP server:** official Python MCP SDK. It wraps `shutin_core` functions as tools.
  The same server is used by **The Medium** in the app and by **Kiro** during development.
- **Agent:** an LLM provider behind a thin adapter interface (provider not decided yet), plus a
  **rule-based fallback** with the same output shape.
- **Frontend:** React + TypeScript + Vite, Tailwind CSS, Plotly.js for the 3D cloud and time-series charts.
  No Streamlit or Dash.
- **Deploy:** frontend on a static host; backend on a free-tier container host. Judges must be able to
  open the app with no install and no login.

## Repository layout
```
shut-in/
  .kiro/            # steering, specs, hooks: committed, never git-ignored
  core/shutin_core/ # ingest, timeline, replay, seismic_stats, geomech, forecast
  core/tests/       # unit + property-based tests
  api/              # FastAPI app
  mcp_server/       # MCP tools over shutin_core
  agent/            # The Medium: prompt, tool routing, fallback
  web/              # React frontend
  config/           # stress_state.yaml (every value sourced), clock offsets, traffic-light thresholds
  data/             # small processed samples only; raw data stays outside the repo
  docs/
  LICENSE           # MIT
```

## Non-negotiable rules
1. **LLMs never produce physics numbers.** Every number shown to the user comes from `shutin_core`
   through an API endpoint or an MCP tool. Agent prompts must state this. Agent output must cite the tool.
2. **One source of truth for data contracts.** Pydantic models in `shutin_core/schemas.py`.
   TypeScript types in `web/` are generated from them, never hand-written.
3. **Canonical time is UTC.** Store `datetime` values timezone-aware. Convert source clocks at ingest
   time with an explicit, configurable offset (see domain-physics.md).
4. **Units are explicit.** Field units in the core and UI (psi, bbl, bpm, ft, °F). Use SI only inside
   formulas that need it (e.g. seismogenic index in m³) and convert at function boundaries. Variable
   names carry units: `p_treat_psi`, `q_slurry_bpm`, `v_inj_bbl`, `depth_tvd_ft`.
5. **Pure, testable core.** Physics/stats functions take arrays/dataclasses and return dataclasses.
   No hidden globals. Every public function gets at least one Hypothesis property test.
6. **Graceful degradation.** If the LLM is slow or down, the UI keeps replaying. Agent calls are async
   and never block the replay loop. The fallback produces the alert text.
7. **Raw data is not committed.** Commit ingest scripts and small processed demo slices (< 20 MB total)
   with a README that names the GDR source.

## MCP tools (initial set, P1)
| Tool | Returns |
|---|---|
| `get_replay_state(t_utc)` | pressures, rate, cumulative volume, traffic-light level, recent events summary |
| `get_seismicity(t_from, t_to, min_quality)` | event list or stats (count, Mw max, b-value, Mc) |
| `get_fault_planes(stage)` | fitted planes (strike, dip, centroid, n_events, fit quality) |
| `assess_slip(plane_id, p_bh_psi)` | slip tendency, ΔCFS, stress inputs with sources |
| `forecast_seismicity(v_add_bbl, rate_bpm)` (P2) | expected N(≥M), P(M ≥ m), parameters used |
