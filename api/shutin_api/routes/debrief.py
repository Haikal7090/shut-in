"""DEBRIEF routes: the annotated timeline and the post-job report (Requirements 12.1, 12.2).

=======================================  ===================================================
Route                                    Returns
=======================================  ===================================================
``GET /debrief/timeline?stage``          ``list[TimelineEntry]``: key moments and traffic-light
                                         level changes of the stage, sorted by time
``POST /medium/report`` (``ReportRequest``)
                                         :class:`ReportResponse`: the Markdown report drafted by
                                         The Medium from MCP tool results, its citations and the
                                         three checks (``report_drafted``,
                                         ``report_format_valid``, ``every_number_cites_tool``)
                                         with ``satisfied`` as their conjunction
=======================================  ===================================================

Every number in the report comes from an MCP tool and is cited; the timeline labels come from
``shutin_core``. The report is rule-based (no LLM), so it never waits on a provider. A failed
tool is stated as unavailable in the text and listed in ``unavailable_tools``; the response is
still 200. Unknown stage: 404. The Medium not running: 503. Traffic-light thresholds are
training settings, not regulatory limits, and the report says so.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from shutin_core.debrief import build_timeline
from shutin_core.errors import UnknownStageError
from shutin_core.repository import StageRepository
from shutin_core.schemas import ReportRequest, ReportResponse, TimelineEntry

from shutin_api.dependencies import MediumDep, RepositoryDep
from shutin_api.errors import ERROR_RESPONSES
from shutin_api.medium_host import MediumNotRunningError

__all__ = ["router"]

router = APIRouter(responses=ERROR_RESPONSES)


def _require_stage(repo: StageRepository, stage: int) -> None:
    loaded = repo.stages()
    if isinstance(stage, bool) or stage not in loaded:
        raise UnknownStageError(stage, available=loaded)


@router.get("/debrief/timeline", response_model=list[TimelineEntry], tags=["debrief"])
def get_debrief_timeline(
    repo: RepositoryDep, stage: Annotated[int, Query(description="Stage number.")]
) -> list[TimelineEntry]:
    """The annotated timeline of one stage (Requirement 12.1)."""
    _require_stage(repo, stage)
    return build_timeline(repo.bundle(stage), repo.level_changes(stage))


@router.post("/medium/report", response_model=ReportResponse, tags=["debrief", "medium"])
async def post_medium_report(
    req: ReportRequest, repo: RepositoryDep, medium: MediumDep
) -> ReportResponse:
    """Draft and check the post-job report of one stage (Requirement 12.2)."""
    _require_stage(repo, req.stage)
    bundle = repo.bundle(req.stage)
    timeline = build_timeline(bundle, repo.level_changes(req.stage))
    try:
        return await medium.report(
            stage=req.stage,
            t_start_utc=bundle.t_start_utc,
            t_end_utc=bundle.t_end_utc,
            timeline=timeline,
        )
    except MediumNotRunningError:
        raise HTTPException(status_code=503, detail="The Medium is not running") from None
