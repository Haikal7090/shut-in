"""Stage selection for MCP tools whose caller may omit the stage.

The three FORGE stages were pumped on different days, so a UTC instant normally identifies its
stage. The rule, used by every tool that takes an optional ``stage``:

1. An explicit ``stage`` wins. It must be loaded (:class:`~shutin_core.errors.UnknownStageError`
   otherwise).
2. Otherwise each candidate instant is tried in the order given. A stage matches an instant ``t``
   when ``bundle.t_start_utc <= t <= bundle.t_end_utc`` (the stage's replay window: telemetry
   start to at least 4 h after shut-in, or the last event if later). If several stage windows
   contain ``t``, the stage with the **latest start** is chosen: it is the stage that was active
   most recently at ``t``. The first instant that matches any stage decides.
3. If no instant matches, the tool fails with a message that lists the loaded stage windows.
   Tools that accept no instant (or got none) pass a ``default_stage`` instead.

Only comparisons happen here; no physics.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from shutin_core.repository import StageRepository

__all__ = ["StageChoice", "choose_stage"]


@dataclass(frozen=True, slots=True)
class StageChoice:
    """The stage a tool works on, and how it was chosen (copied into the envelope ``sources``)."""

    stage: int
    how: str


def choose_stage(
    repository: StageRepository,
    stage: int | None,
    instants: Sequence[tuple[str, datetime]] = (),
    *,
    default_stage: int | None = None,
) -> StageChoice:
    """Pick the stage for a tool call (rule in the module docstring).

    Args:
        repository: The loaded stages.
        stage: Stage given by the caller, or ``None`` to resolve it.
        instants: ``(argument name, aware UTC datetime)`` pairs to resolve from, in priority order.
        default_stage: Stage used when ``stage`` is ``None`` and ``instants`` is empty.

    Returns:
        The chosen stage and a one-line note on how it was chosen.

    Raises:
        UnknownStageError: ``stage`` or ``default_stage`` is not loaded.
        ValueError: No stage window contains any of ``instants``, or there is nothing to resolve
            from.
    """
    if stage is not None:
        repository.bundle(stage)  # raises UnknownStageError when the stage is not loaded
        return StageChoice(stage, "given by the caller")

    for name, t in instants:
        matches = [
            s
            for s in repository.stages()
            if repository.bundle(s).t_start_utc <= t <= repository.bundle(s).t_end_utc
        ]
        if matches:
            chosen = max(matches, key=lambda s: repository.bundle(s).t_start_utc)
            bundle = repository.bundle(chosen)
            return StageChoice(
                chosen,
                f"resolved from {name}={t.isoformat()}: inside the stage {chosen} replay window "
                f"{bundle.t_start_utc.isoformat()} to {bundle.t_end_utc.isoformat()}",
            )

    if not instants and default_stage is not None:
        repository.bundle(default_stage)
        return StageChoice(default_stage, "config/app.yaml demo.default_stage (no stage given)")

    if not instants:
        raise ValueError("stage is required: no stage and no time to resolve it from")
    windows = "; ".join(
        f"stage {s}: {repository.bundle(s).t_start_utc.isoformat()} to "
        f"{repository.bundle(s).t_end_utc.isoformat()}"
        for s in repository.stages()
    )
    names = ", ".join(f"{name}={t.isoformat()}" for name, t in instants)
    raise ValueError(
        f"no loaded stage replay window contains {names}; pass stage explicitly. "
        f"Loaded windows: {windows}"
    )
