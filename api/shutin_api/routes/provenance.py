"""``GET /provenance``: what the data-provenance panel shows (Req. 3.3, 10.2, 10.2a, 10.2b).

Returns :meth:`StageRepository.provenance <shutin_core.repository.StageRepository.provenance>`:

* ``datasets``: the dataset credits from the stage manifest (GDR 1379 pumping telemetry, Liberty
  Oilfield Services; GDR 1558 microseismic catalogue, Dyer, Karvounis & Bethmann, Geo-Energie
  Suisse, CC-BY; GDR 1283 when the survey trajectory is used);
* ``clock_offset_h``: the ``.FPA`` clock offset applied at ingest (-5 = UTC−5; the minute-level
  offset is not verified);
* ``stress_sources``: the citation of every stress value used by the slip assessment, including
  both σhmin scenarios;
* ``alignment``: the clock-alignment check (located events in the 30 min before versus after
  pump start).

``stage`` is optional here, unlike the per-stage data routes: the panel opens with the app, and
the datasets, offset and stress sources are the same for every FORGE stage (only the alignment
result differs). Omitted, it is the stage the app opens on (``GET /stages`` ``default_stage``:
``demo.default_stage`` from ``config/app.yaml``, Stage 3). An unknown stage is a 404.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from shutin_core.schemas import ProvenanceInfo

from shutin_api.dependencies import RepositoryDep
from shutin_api.errors import ERROR_RESPONSES
from shutin_api.routes.stages import default_stage

__all__ = ["router"]

router = APIRouter(responses=ERROR_RESPONSES)


@router.get("/provenance", response_model=ProvenanceInfo, tags=["provenance"])
def get_provenance(
    repo: RepositoryDep,
    stage: Annotated[
        int | None,
        Query(description="Stage number (1, 2 or 3); omit for the stage the app opens on (3)."),
    ] = None,
) -> ProvenanceInfo:
    """Datasets with authors, clock offset, stress-value sources and the clock-alignment result."""
    return repo.provenance(default_stage(repo) if stage is None else stage)
