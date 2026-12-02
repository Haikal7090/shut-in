"""SHUT-IN MCP server: five tools over ``shutin_core`` (Requirements 9.1, 11.2).

Built with the official MCP Python SDK (``mcp`` 1.x, ``FastMCP``). Every tool returns a
:class:`~shutin_core.schemas.ToolEnvelope`: the core result unchanged, ``values`` (the result's
numbers, flattened for citation) and ``sources`` (where each number came from). The Pydantic return
types become the tools' output schemas, so clients get validated structured content.

Tools
-----
* ``get_replay_state(t_utc, stage=None)``: pressures, rate, cumulative volume, traffic light,
  recent events and visible-event count at a UTC instant.
* ``get_seismicity(t_from, t_to, min_quality=None, stage=None)``: count, Mw max, Mc and b-value
  (Aki–Utsu, bootstrap uncertainty with a fixed seed so results are reproducible) over a window.
* ``get_fault_planes(stage)``: PCA fault planes of the stage and their angle to the published mean
  plane.
* ``assess_slip(plane_id, p_bh_psi, scenario="literature", mu=None, stage=None, t_utc=None)``:
  slip-tendency band over the SHmax range and ΔCFS on one plane at a given bottomhole pressure.
* ``forecast_seismicity(v_add_bbl, rate_bpm, stage=None, t_utc=None, m_values=None)`` (P2): the
  FORECAST what-if from data up to the clock: seismogenic index Σ, b, Mc, expected N(≥m) and
  P(M ≥ m) for the added volume, and the post-shut-in Omori decay
  (:meth:`StageRepository.forecast_at <shutin_core.repository.StageRepository.forecast_at>`).

Stage selection when ``stage`` is omitted (:mod:`shutin_mcp.stages`): the stage whose replay window
``[t_start_utc, t_end_utc]`` contains the instant (latest start wins if windows overlap).
``get_seismicity`` resolves from ``t_to`` first, then ``t_from``. ``assess_slip`` and
``forecast_seismicity`` resolve from their optional ``t_utc``; without ``t_utc`` they use
``demo.default_stage`` from ``config/app.yaml`` (unless ``stage`` is given) and the end of that
stage's replay window, recorded in ``sources["t_utc"]`` / ``sources["time_basis"]``.
Plane ids (``Fault-0``, ``Fault-1``, ...) repeat across stages, so a plane is always looked up in
one stage, never searched across stages.

Layering: tool bodies only select inputs and call core or repository functions; no physics or
statistics arithmetic happens here (design, "Layering rules"). Errors from the core (unknown stage
or plane, naive datetime, out-of-range value) come back to the client as MCP tool errors whose
message names the argument; they never include file paths.

Hosting
-------
* Kiro (development): ``python -m shutin_mcp`` runs this server over stdio
  (``.kiro/settings/mcp.json``).
* The app: the API process builds one :class:`~shutin_core.repository.StageRepository` and calls
  :func:`create_mcp_server` with it, so The Medium and the REST routes share the same loaded data.
"""

import logging
import os
from pathlib import Path
from typing import Annotated, Final, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from shutin_core.config import load_app_config, read_yaml
from shutin_core.geomech.slip import assess_slip as core_assess_slip  # the tool is `assess_slip`
from shutin_core.geomech.stress import load_stress_state
from shutin_core.repository import StageRepository
from shutin_core.forecast import DEFAULT_FORECAST_M_VALUES, MAX_RATE_BPM
from shutin_core.schemas import (
    FORECAST_MAX_M_VALUES,
    FORECAST_MAX_V_ADD_BBL,
    FaultPlane,
    ForecastMagnitude,
    ForecastResult,
    ReplayState,
    SeismicStats,
    ShminScenario,
    SlipAssessment,
    ToolEnvelope,
    UtcDatetime,
)
from shutin_core.seismic_stats import DEFAULT_N_BOOTSTRAP, window_stats

from shutin_mcp.envelope import (
    fault_planes_envelope,
    forecast_envelope,
    replay_state_envelope,
    seismicity_envelope,
    slip_envelope,
)
from shutin_mcp.stages import choose_stage

__all__ = [
    "SEISMICITY_SEED",
    "SERVER_NAME",
    "TOOL_NAMES",
    "create_mcp_server",
    "find_repo_root",
    "load_default_repository",
]

logger = logging.getLogger(__name__)

SERVER_NAME: Final[str] = "shutin"

TOOL_NAMES: Final[tuple[str, ...]] = (
    "get_replay_state",
    "get_seismicity",
    "get_fault_planes",
    "assess_slip",
    "forecast_seismicity",
)
"""The tool names (tech.md, "MCP tools"): the four P1 tools and the P2 forecast. The Medium cites
these names."""

SEISMICITY_SEED: Final[int] = 0
"""Bootstrap seed for ``get_seismicity``: the same window always gives the same b uncertainty."""

SERVER_INSTRUCTIONS: Final[str] = (
    "SHUT-IN replays the Utah FORGE 16A(78)-32 stimulation (April 2022, stages 1-3). Every number "
    "these tools return is computed by the deterministic shutin_core package. Never compute, "
    "estimate or round physics numbers yourself: state numbers exactly as given in a tool "
    "result's `values`, and cite the tool name and its `t_utc` (for example 'slip tendency 0.82 "
    "on Fault-3 (assess_slip @ 18:16:36 UTC)'). `sources` names where each value came from. "
    "Times are ISO 8601 UTC with a timezone (e.g. 2022-04-21T18:16:36Z). Traffic-light "
    "thresholds are training / calibration settings, not regulatory limits. Low-confidence "
    "(Boot) events have approximate locations and magnitudes; say so when they matter."
)

# ---- Argument types (become the tools' input schemas) ---------------------------------------------

UtcInstant = Annotated[
    UtcDatetime,
    Field(
        description="ISO 8601 instant with a timezone, e.g. 2022-04-21T18:16:36Z. "
        "Naive times (no timezone) are rejected."
    ),
]
OptionalStage = Annotated[
    int | None,
    Field(
        description="Stage number (1, 2 or 3). Omit to resolve it from the time argument: the "
        "stage whose replay window contains that time."
    ),
]
MinQuality = Annotated[
    Literal["verified", "low_confidence", "unlocated"] | None,
    Field(
        description="Worst location-quality tier to include: 'verified' (L2 only), "
        "'low_confidence' (L2 + Boot) or 'unlocated' / omitted (all events except check shots)."
    ),
]
PlaneId = Annotated[str, Field(description="Fault-plane id from get_fault_planes, e.g. 'Fault-0'.")]
BottomholePressure = Annotated[
    float,
    Field(
        ge=0.0,
        le=15000.0,
        description="Fluid (bottomhole) pressure on the plane in psi, 0 to 15,000. Take it from "
        "a tool result; do not compute it.",
    ),
]
Scenario = Annotated[
    ShminScenario,
    Field(
        description="σhmin scenario: 'literature' (0.752 psi/ft, default) or 'isip_upper_bound' "
        "(0.905 psi/ft, ISIP-implied from the job reports)."
    ),
]
Mu = Annotated[
    float | None,
    Field(
        description="Friction coefficient μ in [0.3, 1.0] that slip tendency is compared with. "
        "Omit for the configured default."
    ),
]
OptionalInstant = Annotated[
    UtcDatetime | None,
    Field(
        description="Replay instant this assessment refers to (ISO 8601 with timezone). Selects "
        "the stage when `stage` is omitted and is echoed as the envelope t_utc. Omit to use "
        "demo.default_stage and the end of its replay window."
    ),
]

AddedVolume = Annotated[
    float,
    Field(
        ge=0.0,
        le=FORECAST_MAX_V_ADD_BBL,
        allow_inf_nan=False,
        description=f"Additional volume to pump in the what-if, in bbl, 0 to "
        f"{FORECAST_MAX_V_ADD_BBL:,.0f}.",
    ),
]
InjectionRate = Annotated[
    float,
    Field(
        gt=0.0,
        le=MAX_RATE_BPM,
        allow_inf_nan=False,
        description=f"Injection rate of the added volume in bpm (bbl/min), above 0 and at most "
        f"{MAX_RATE_BPM:g}. It sets duration_min only: the seismogenic-index model depends on "
        "volume, not rate.",
    ),
]
ForecastMagnitudes = Annotated[
    list[ForecastMagnitude] | None,
    Field(
        min_length=1,
        max_length=FORECAST_MAX_M_VALUES,
        description=f"Magnitudes Mw (-3 to 4, at most {FORECAST_MAX_M_VALUES}) to report expected "
        "N(>=m) and P(M>=m) for. Omit for the defaults "
        f"{', '.join(repr(m) for m in DEFAULT_FORECAST_M_VALUES)}.",
    ),
]
ForecastInstant = Annotated[
    UtcDatetime | None,
    Field(
        description="Replay clock (ISO 8601 with timezone): only events and injected volume at or "
        "before it are used. Selects the stage when `stage` is omitted and is echoed as the "
        "envelope t_utc. Omit to use the end of the stage replay window (demo.default_stage when "
        "`stage` is omitted too)."
    ),
]

# Concrete envelope types: their JSON schemas are the tools' output schemas.
ReplayStateEnvelope = ToolEnvelope[ReplayState]
SeismicityEnvelope = ToolEnvelope[SeismicStats]
FaultPlanesEnvelope = ToolEnvelope[list[FaultPlane]]
SlipEnvelope = ToolEnvelope[SlipAssessment]
ForecastEnvelope = ToolEnvelope[ForecastResult]

_READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


# ---- Server factory -------------------------------------------------------------------------------


def create_mcp_server(repository: StageRepository, *, name: str = SERVER_NAME) -> FastMCP:
    """Build the SHUT-IN MCP server over an already-loaded stage repository.

    No I/O happens here; the tools answer from ``repository`` (immutable, safe to share with the
    REST routes in the same process).

    Args:
        repository: The loaded stages (:meth:`StageRepository.load` or
            :func:`load_default_repository`).
        name: MCP server name shown to clients.

    Returns:
        A ``FastMCP`` server with the tools in :data:`TOOL_NAMES`. Run it with
        ``server.run("stdio")``, or connect an in-process client to ``server._mcp_server``.
    """
    server = FastMCP(name=name, instructions=SERVER_INSTRUCTIONS)

    @server.tool(
        name="get_replay_state",
        title="Replay state at a UTC instant",
        annotations=_READ_ONLY,
        structured_output=True,
    )
    def get_replay_state(t_utc: UtcInstant, stage: OptionalStage = None) -> ReplayStateEnvelope:
        """Stage state at a UTC instant of the replay.

        Returns the telemetry frame (treating and line pressure in psi, slurry rate in bpm,
        temperature in °F, cumulative injected volume v_inj_bbl), the traffic-light level over its
        trailing window (training thresholds, not regulatory limits), the recent events (newest
        first), n_visible (events up to t_utc) and post_telemetry. After the .FPA recording ends,
        rate is 0 and pressures are missing (not zero). values holds the numbers to cite.
        """
        choice = choose_stage(repository, stage, [("t_utc", t_utc)])
        state = repository.replay(choice.stage).state_at(t_utc)
        return replay_state_envelope(
            state,
            choice=choice,
            manifest=repository.manifest(choice.stage),
            provenance=repository.provenance(choice.stage),
        )

    @server.tool(
        name="get_seismicity",
        title="Seismic statistics over a time window",
        annotations=_READ_ONLY,
        structured_output=True,
    )
    def get_seismicity(
        t_from: UtcInstant,
        t_to: UtcInstant,
        min_quality: MinQuality = None,
        stage: OptionalStage = None,
    ) -> SeismicityEnvelope:
        """Seismic statistics of one stage over [t_from, t_to] (both ends included).

        Returns the event count, the largest Mw, the magnitude of completeness Mc (maximum
        curvature + 0.2) and the Aki–Utsu b-value with a bootstrap standard deviation and
        interval, or 'insufficient_data' when fewer than 50 events are above Mc. Check shots are
        always excluded. When stage is omitted it is resolved from t_to, then t_from.
        """
        choice = choose_stage(repository, stage, [("t_to", t_to), ("t_from", t_from)])
        stats = window_stats(
            repository.replay(choice.stage).events,
            t_from,
            t_to,
            min_quality,
            n_bootstrap=DEFAULT_N_BOOTSTRAP,
            seed=SEISMICITY_SEED,
        )
        return seismicity_envelope(
            stats,
            choice=choice,
            t_from=t_from,
            t_to=t_to,
            min_quality=min_quality,
            provenance=repository.provenance(choice.stage),
            n_bootstrap=DEFAULT_N_BOOTSTRAP,
            seed=SEISMICITY_SEED,
        )

    @server.tool(
        name="get_fault_planes",
        title="Fault planes fitted to the event cloud",
        annotations=_READ_ONLY,
        structured_output=True,
    )
    def get_fault_planes(
        stage: Annotated[int, Field(description="Stage number (1, 2 or 3).")],
    ) -> FaultPlanesEnvelope:
        """Fault planes of a stage, fitted by PCA to verified (L2) event clusters.

        Each plane has a strike and dip (degrees, right-hand rule), a unit normal (East, North,
        Down), a centroid in ft (East, North, TVD), n_events and a planarity in [0, 1]. values also
        gives each plane's angle to the published mean microseismic plane (strike N15°E, dip 80°;
        Brisson & Lecampion 2026). Planes are fitted on the whole stage catalogue.
        """
        choice = choose_stage(repository, stage)
        bundle = repository.bundle(choice.stage)
        stress = repository.stress
        return fault_planes_envelope(
            repository.planes(choice.stage),
            choice=choice,
            t_utc=bundle.t_end_utc,
            angles_deg=repository.fault_plane_validation(choice.stage),
            within_tolerance=repository.fault_plane_within_tolerance(choice.stage),
            reference_strike_deg=stress.validation_plane_strike_deg,
            reference_dip_deg=stress.validation_plane_dip_deg,
            plane_tolerance_deg=repository.app_cfg.validation.plane_tolerance_deg,
            provenance=repository.provenance(choice.stage),
        )

    @server.tool(
        name="assess_slip",
        title="Slip tendency and ΔCFS on a fault plane",
        annotations=_READ_ONLY,
        structured_output=True,
    )
    def assess_slip(
        plane_id: PlaneId,
        p_bh_psi: BottomholePressure,
        scenario: Scenario = "literature",
        mu: Mu = None,
        stage: OptionalStage = None,
        t_utc: OptionalInstant = None,
    ) -> SlipEnvelope:
        """Slip tendency and ΔCFS on one fitted plane at a given bottomhole pressure.

        Slip tendency Ts = τ / (σn − p) is reported as a band (ts_min, ts_mid, ts_max) over the
        configured SHmax range, because SHmax magnitude is poorly constrained; compare it with
        mu. ΔCFS (psi) is relative to the pre-job hydrostatic pore pressure, positive toward
        failure. All ts values are null when the effective normal stress is not positive (see
        reason). Inputs and their sources (stress gradients, depth, scenario) are included.
        """
        if t_utc is None:
            choice = choose_stage(
                repository, stage, default_stage=repository.app_cfg.demo.default_stage
            )
            envelope_t_utc = repository.bundle(choice.stage).t_end_utc
            t_utc_note = (
                "no t_utc given: end of the stage replay window (the plane is fitted on the "
                "whole stage catalogue)"
            )
        else:
            choice = choose_stage(repository, stage, [("t_utc", t_utc)])
            envelope_t_utc = t_utc
            t_utc_note = "caller input: replay instant this assessment refers to"
        mu_value = repository.stress.mu_default if mu is None else mu
        assessment = core_assess_slip(
            repository.plane(choice.stage, plane_id),
            p_bh_psi,
            repository.stress,
            scenario,
            mu_value,
        )
        return slip_envelope(
            assessment, choice=choice, t_utc=envelope_t_utc, t_utc_note=t_utc_note
        )

    @server.tool(
        name="forecast_seismicity",
        title="Seismicity forecast for added injection (what-if)",
        annotations=_READ_ONLY,
        structured_output=True,
    )
    def forecast_seismicity(
        v_add_bbl: AddedVolume,
        rate_bpm: InjectionRate,
        stage: OptionalStage = None,
        t_utc: ForecastInstant = None,
        m_values: ForecastMagnitudes = None,
    ) -> ForecastEnvelope:
        """FORECAST what-if: expected event count N(>=m) and probability P(M>=m) if v_add_bbl more
        is pumped, using only the data up to t_utc.

        The seismogenic index sigma, the b-value and Mc are estimated from the stage's events and
        injected volume up to t_utc; N(>=m) = V_add * 10^(sigma - b*m) and P(M>=m) = 1 - exp(-N).
        After shut-in a modified Omori decay n(t) = K/(c + t)^p is fitted, with the modelled rate
        now and the expected remaining events over the horizon. sources.status and
        sources.omori_status say which parts are available; unavailable numbers are absent from
        values. Per-magnitude values are keyed m={m}.expected_n_ge_m and m={m}.prob_m_ge (e.g.
        m=1.0.prob_m_ge). A statistical model of event counts, not a prediction of one event.
        """
        if t_utc is None:
            choice = choose_stage(
                repository, stage, default_stage=repository.app_cfg.demo.default_stage
            )
            clock = repository.bundle(choice.stage).t_end_utc
            t_utc_note = (
                "no t_utc given: end of the stage replay window, so the forecast uses the whole "
                "stage catalogue and telemetry"
            )
        else:
            choice = choose_stage(repository, stage, [("t_utc", t_utc)])
            clock = t_utc
            t_utc_note = "caller input: replay clock; only data at or before it is used"
        result = repository.forecast_at(choice.stage, clock, v_add_bbl, rate_bpm, m_values)
        return forecast_envelope(result, choice=choice, t_utc_note=t_utc_note)

    return server


# ---- Default repository (adapters and the stdio entry point) --------------------------------------


def find_repo_root() -> Path:
    """The SHUT-IN repository root: the first directory holding ``config/app.yaml``.

    Searched upward from this package (editable install) and then from the working directory.

    Raises:
        FileNotFoundError: No such directory was found.
    """
    starts = (Path(__file__).resolve().parent, Path.cwd().resolve())
    for start in starts:
        for directory in (start, *start.parents):
            if (directory / "config" / "app.yaml").is_file():
                return directory
    raise FileNotFoundError(
        "cannot find the SHUT-IN repository root (a directory with config/app.yaml) above the "
        "shutin_mcp package or the working directory"
    )


def load_default_repository(
    data_dir: str | os.PathLike[str] | None = None,
    *,
    repo_root: str | os.PathLike[str] | None = None,
) -> StageRepository:
    """Load the stage repository from the committed config and the processed demo slices.

    Reads ``config/app.yaml`` and ``config/stress_state.yaml`` under the repository root, and the
    slices from ``data_dir``, else the ``SHUTIN_DATA_DIR`` environment variable, else
    ``data/processed``. A relative data directory is resolved against the repository root, so the
    server finds the data whatever working directory the MCP client starts it in.

    Args:
        data_dir: Processed-slice root; overrides ``SHUTIN_DATA_DIR``.
        repo_root: Repository root; default :func:`find_repo_root`.

    Returns:
        The loaded repository (every available stage).

    Raises:
        FileNotFoundError: The repository root, a config file or the slices are missing.
        pydantic.ValidationError: ``config/app.yaml`` is invalid.
        StressConfigError: ``config/stress_state.yaml`` has a missing, unsourced or TODO value.
    """
    root = Path(repo_root) if repo_root is not None else find_repo_root()
    chosen = data_dir if data_dir is not None else os.environ.get("SHUTIN_DATA_DIR")
    data_path = Path(chosen) if chosen else Path("data") / "processed"
    if not data_path.is_absolute():
        data_path = root / data_path

    app_cfg = load_app_config(read_yaml(root / "config" / "app.yaml"))
    stress = load_stress_state(read_yaml(root / "config" / "stress_state.yaml"))
    repository = StageRepository.load(data_path, app_cfg, stress)
    logger.info("SHUT-IN MCP: loaded stages %s", repository.stages())
    return repository
