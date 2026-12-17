# shutin-mcp

Deterministic **Model Context Protocol (MCP)** server over `shutin_core`, built with the official MCP Python SDK (`mcp` 1.x, `FastMCP`).

`shutin-mcp` is the single source of truth for all numerical engineering outputs in SHUT-IN. The exact same server powers **The Medium** (in-app copilot) and external MCP clients such as **Claude Code**, **Claude Desktop**, and **Kiro**—ensuring AI agents never invent physics numbers and can cite the exact deterministic tool behind every value.

---

## Tools

All five tools are **read-only** and query the processed Utah FORGE Well 16A(78)-32 stimulation slices.

| Tool | Parameters | Returns (`ToolEnvelope.result`) |
|---|---|---|
| `get_replay_state` | `t_utc`, `stage=None` | `ReplayState`: wellhead/bottomhole pressures, injection rate, cumulative volume, traffic-light status, and recent microseismic events. |
| `get_seismicity` | `t_from`, `t_to`, `min_quality=None`, `stage=None` | `SeismicStats`: event count, $M_{w,\max}$, magnitude of completeness $M_c$, and $b$-value (bootstrap seed `0`). |
| `get_fault_planes` | `stage` | `list[FaultPlane]`, plus each fitted plane's angle to the published mean plane in `values`. |
| `assess_slip` | `plane_id`, `p_bh_psi`, `scenario="literature"`, `mu=None`, `stage=None`, `t_utc=None` | `SlipAssessment`: slip-tendency band across the $S_{H\max}$ range, $\Delta\text{CFS}$, and sourced stress inputs. |
| `forecast_seismicity` | `v_add_bbl`, `rate_bpm`, `stage=None`, `t_utc=None`, `m_values=None` | `ForecastResult`: seismogenic index $\Sigma$, $b$-value, $M_c$, expected $N(\ge m)$ and $P(M \ge m)$ for added volume, plus post-shut-in Omori decay (strictly using data up to `t_utc`). |

### Response contract (`ToolEnvelope`)

Every tool returns a structured `ToolEnvelope` with five fields:

- `tool`: Name of the invoked MCP tool.
- `t_utc`: Canonical evaluation timestamp in ISO 8601 format with timezone (naive timestamps are rejected).
- `result`: Typed Pydantic output from `shutin_core`.
- `values`: Flat dictionary of exact numerical outputs used for automated citation verification.
- `sources`: Provenance list naming the dataset slices, configuration files, or literature references behind the calculation.

When `stage` is omitted, it is automatically resolved from the time argument (selecting the stage whose replay window contains `t_utc`). See `shutin_mcp/server.py` and `shutin_mcp/stages.py` for implementation details.

---

## Install and run

Install `shutin-core` and `shutin-mcp` in editable mode from the repository root:

```powershell
python -m pip install -e "core[ingest]" -e mcp_server
python -m shutin_mcp          # starts stdio MCP server (logs written to stderr)
```

### Configuration & environment variables

| Variable | Default | Description |
|---|---|---|
| `SHUTIN_DATA_DIR` | `data/processed` | Directory containing processed `stage{N}/` Parquet slices (relative paths resolve against the repository root). |
| `SHUTIN_CONFIG_DIR` | `config` | Directory containing `app.yaml` and `stress_state.yaml`. |

---

## Client configuration

Point `command` to your project virtual environment's `python` executable (or launch your MCP client from the activated `.venv`).

### Claude Code (`.mcp.json`) & Claude Desktop (`claude_desktop_config.json`)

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

### Kiro (`.kiro/settings/mcp.json`)

```json
{
  "mcpServers": {
    "shutin": {
      "command": "python",
      "args": ["-m", "shutin_mcp"],
      "env": {
        "SHUTIN_DATA_DIR": "data/processed"
      },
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

---

## Programmatic usage (in-process)

Inside `shutin-api` or custom Python services, initialize a single shared repository and attach the MCP server directly:

```python
from shutin_mcp import create_mcp_server, load_default_repository

repository = load_default_repository()
mcp_server = create_mcp_server(repository)
```