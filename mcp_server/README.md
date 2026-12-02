# shutin-mcp

MCP server over `shutin_core`, built with the official MCP Python SDK (`mcp` 1.x, `FastMCP`).
The same server serves The Medium inside the app and the Kiro agent during development.

## Tools

| Tool | Returns (`ToolEnvelope.result`) |
|---|---|
| `get_replay_state(t_utc, stage=None)` | `ReplayState`: pressures, rate, cumulative volume, traffic light, recent events |
| `get_seismicity(t_from, t_to, min_quality=None, stage=None)` | `SeismicStats`: count, Mw max, Mc, b-value (bootstrap seed 0) |
| `get_fault_planes(stage)` | `list[FaultPlane]`, plus each plane's angle to the published mean plane in `values` |
| `assess_slip(plane_id, p_bh_psi, scenario="literature", mu=None, stage=None, t_utc=None)` | `SlipAssessment`: slip-tendency band, ΔCFS, stress inputs with sources |
| `forecast_seismicity(v_add_bbl, rate_bpm, stage=None, t_utc=None, m_values=None)` (P2) | `ForecastResult`: Σ, b, Mc, expected N(≥m) and P(M ≥ m) for the added volume, post-shut-in Omori decay; only data up to `t_utc` |

Every tool returns a `ToolEnvelope` (`tool`, `t_utc`, `result`, `sources`, `values`). `values` holds
the result's numbers for citation; `sources` names where they came from. Times are ISO 8601 with a
timezone; naive times are rejected. When `stage` is omitted it is resolved from the time argument
(the stage whose replay window contains it). See `shutin_mcp/server.py` and `shutin_mcp/stages.py`.

## Install and run

```powershell
python -m pip install -e "core[ingest]" -e mcp_server
python -m shutin_mcp          # stdio server (logs on stderr)
```

Data: `SHUTIN_DATA_DIR` (default `data/processed`; relative paths resolve against the repository
root). Config: `config/app.yaml` and `config/stress_state.yaml`.

In the API process, build one repository and host the same server:

```python
from shutin_mcp import create_mcp_server, load_default_repository

repository = load_default_repository()
mcp_server = create_mcp_server(repository)
```

## Register with Kiro

`.kiro/settings/mcp.json`:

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

`python` must be the project venv's interpreter (start Kiro from the activated `.venv`, or set
`command` to the venv's absolute `python` path). All five tools are read-only.
