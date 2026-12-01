"""Well trajectory for the 3D view (Requirement 4.3).

Two builders, both pure (cell rows or events in, models out). Each returns a :class:`Trajectory`,
which carries the points and the label of the data they came from:

* :func:`parse_survey` reads the directional survey of well 16A(78)-32 from DOE GDR submission
  1283 ("Utah FORGE: Well 16A(78)-32 Drilling Data"). Label: ``"GDR 1283 survey"``.
* :func:`trajectory_from_check_shots` is the fallback for when the survey file is absent: the
  located check shots (``L2 Check``) of the GES catalogue, ordered by depth. Label:
  ``"check_shot_fallback"``.

The label goes to ``StageBundle.trajectory_source`` and to the provenance manifest, so the UI can
say which one it is drawing.

Frame: every point is in the GES local frame used by
:class:`~shutin_core.schemas.SeismicEvent`: origin at ground level at the 16A wellhead,
``x_ft`` = East, ``y_ft`` = North, ``depth_tvd_ft`` = true vertical depth, positive down, all in
feet. Survey azimuths and offsets are used as reported: no grid-convergence or magnetic-declination
correction is applied, so the survey's North reference is assumed to match the GES frame's North.
"""

from __future__ import annotations

import math
import numbers
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np
import numpy.typing as npt

from shutin_core.errors import SurveyParseError
from shutin_core.schemas import QualityTier, SeismicEvent, WellTrajectoryPoint
from shutin_core.units import deg_to_rad, m_to_ft

__all__ = [
    "MAX_HEADER_SCAN_ROWS",
    "SOURCE_CHECK_SHOT_FALLBACK",
    "SOURCE_SURVEY",
    "Trajectory",
    "TrajectorySource",
    "minimum_curvature",
    "parse_survey",
    "trajectory_from_check_shots",
]

TrajectorySource = Literal["GDR 1283 survey", "check_shot_fallback"]
"""Label of the data a trajectory was built from."""

SOURCE_SURVEY: Final[TrajectorySource] = "GDR 1283 survey"
SOURCE_CHECK_SHOT_FALLBACK: Final[TrajectorySource] = "check_shot_fallback"

MAX_HEADER_SCAN_ROWS: Final[int] = 50
"""Default number of leading rows searched for the survey header row."""


@dataclass(frozen=True, slots=True)
class Trajectory:
    """A well trajectory and the label of the data it was built from.

    Attributes:
        points: Stations in well order (survey order, or depth ascending for the check-shot
            fallback), in the GES local frame (ft; origin at ground level at the 16A wellhead;
            depth positive down). Pass ``list(trajectory.points)`` to
            ``StageBundle.well_trajectory``. May be empty only for the check-shot fallback.
        source: ``"GDR 1283 survey"`` or ``"check_shot_fallback"``, for
            ``StageBundle.trajectory_source`` and the provenance manifest.
    """

    points: tuple[WellTrajectoryPoint, ...]
    source: TrajectorySource


# ---- Header recognition -------------------------------------------------------------------------

_Role = Literal["md", "inc", "azi", "tvd", "north", "east"]

_POSITION_ROLES: Final[tuple[_Role, ...]] = ("tvd", "north", "east")
_ANGLE_ROLES: Final[tuple[_Role, ...]] = ("md", "inc", "azi")
_LENGTH_ROLES: Final[tuple[_Role, ...]] = ("md", "tvd", "north", "east")

# Header keys are lower-case with every non-alphanumeric character removed, after unit groups
# such as "(ft)" or "[deg]" and trailing unit words are stripped. So "+N/-S (ft)", "N/S",
# "N(+)/S(-)" and "NS" all become "ns". Absolute grid coordinates ("Northing", "Easting") are
# deliberately not recognised: they are not offsets from the wellhead.
_MD_KEYS: Final = frozenset({"md", "mdrkb", "mdkb", "measureddepth", "measdepth"})
_TVD_KEYS: Final = frozenset({"tvd", "tvdrkb", "tvdkb", "tvdgl", "trueverticaldepth"})
_NORTH_KEYS: Final = frozenset(
    {"n", "ns", "north", "northsouth", "localn", "localnorth", "localns", "northoffset", "nsoffset"}
)
_EAST_KEYS: Final = frozenset(
    {"e", "ew", "east", "eastwest", "locale", "localeast", "localew", "eastoffset", "ewoffset"}
)

_FT_PER_M: Final[float] = m_to_ft(1.0)
_FT_PER_UNIT: Final[Mapping[str, float]] = {
    # US survey feet differ from international feet by 2 ppm; both are treated as ft.
    "ft": 1.0,
    "feet": 1.0,
    "foot": 1.0,
    "usft": 1.0,
    "ftus": 1.0,
    "m": _FT_PER_M,
    "meter": _FT_PER_M,
    "meters": _FT_PER_M,
    "metre": _FT_PER_M,
    "metres": _FT_PER_M,
}
_ANGLE_UNIT_TOKENS: Final = frozenset({"deg", "degs", "degree", "degrees", "°"})

_GROUP_RE: Final = re.compile(r"[(\[]([^)\]]*)[)\]]")
_TOKEN_SPLIT_RE: Final = re.compile(r"[\s,]+")
_NON_ALNUM_RE: Final = re.compile(r"[^a-z0-9]")
_THOUSANDS_RE: Final = re.compile(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d*)?")


@dataclass(frozen=True, slots=True)
class _Column:
    index: int
    header: str
    ft_per_unit: float | None  # None: the header names no length unit


def _ft_per_unit(token: str) -> float | None:
    """Feet per unit for a length-unit token such as ``"ft"``, ``"US ft"`` or ``"m"``."""
    return _FT_PER_UNIT.get(re.sub(r"[\s.]", "", token.strip().lower()))


def _role_of(key: str) -> _Role | None:
    if key in _MD_KEYS:
        return "md"
    if key.startswith("inc"):  # inc, incl, inclination
        return "inc"
    if key in {"az", "azm"} or "azi" in key:  # azi, azim, azimuth, gridazimuth, ...
        return "azi"
    if key in _TVD_KEYS:
        return "tvd"
    if key in _NORTH_KEYS:
        return "north"
    if key in _EAST_KEYS:
        return "east"
    return None


def _classify_header(cell: object) -> tuple[_Role | None, float | None]:
    """Return the survey role of a header cell and the length unit it names (feet per unit)."""
    text = "" if cell is None else str(cell).strip().lower()
    ft_per_unit: float | None = None
    for group in _GROUP_RE.findall(text):
        factor = _ft_per_unit(group)
        if factor is not None:
            ft_per_unit = factor
    tokens = [t for t in _TOKEN_SPLIT_RE.split(_GROUP_RE.sub(" ", text)) if t]
    while len(tokens) > 1:  # trailing unit words: "MD ft", "Inc deg"
        factor = _ft_per_unit(tokens[-1])
        if factor is not None:
            ft_per_unit = factor
        elif tokens[-1] not in _ANGLE_UNIT_TOKENS:
            break
        tokens.pop()
    return _role_of(_NON_ALNUM_RE.sub("", "".join(tokens))), ft_per_unit


def _header_columns(row: Sequence[object]) -> dict[_Role, _Column]:
    """Map each recognised role to its first column in ``row``."""
    columns: dict[_Role, _Column] = {}
    for index, cell in enumerate(row):
        role, ft_per_unit = _classify_header(cell)
        if role is not None and role not in columns:
            columns[role] = _Column(index=index, header=str(cell).strip(), ft_per_unit=ft_per_unit)
    return columns


# ---- Cell values --------------------------------------------------------------------------------


def _cell(row: Sequence[object], index: int) -> object:
    return row[index] if index < len(row) else None


def _text(cell: object) -> str:
    return "" if cell is None else str(cell)


def _parse_number(cell: object) -> float | None:
    """A finite float from a numeric or numeric-text cell; ``None`` for blank or non-numeric."""
    if cell is None or isinstance(cell, bool):
        return None
    if isinstance(cell, numbers.Real):
        value = float(cell)
    elif isinstance(cell, str):
        text = cell.strip()
        if _THOUSANDS_RE.fullmatch(text):  # "1,234.5"; a bare decimal comma is not accepted
            text = text.replace(",", "")
        try:
            value = float(text)
        except ValueError:
            return None
    else:
        return None
    return value if math.isfinite(value) else None


def _parse_offset(cell: object, positive: str, negative: str) -> float | None:
    """Like :func:`_parse_number`, also accepting a direction letter: ``"12.5 S"`` → ``-12.5``."""
    value = _parse_number(cell)
    if value is not None or not isinstance(cell, str):
        return value
    text = cell.strip().upper()
    for letter, sign in ((positive, 1.0), (negative, -1.0)):
        if text.endswith(letter):
            body = text[:-1]
        elif text.startswith(letter):
            body = text[1:]
        else:
            continue
        magnitude = _parse_number(body)
        if magnitude is not None:
            return sign * magnitude
    return None


def _parse_role(role: _Role, cell: object) -> float | None:
    if role == "north":
        return _parse_offset(cell, "N", "S")
    if role == "east":
        return _parse_offset(cell, "E", "W")
    return _parse_number(cell)


# ---- Survey table -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Station:
    row_no: int
    values: dict[_Role, float | None]


def _read_stations(
    numbered_rows: Iterator[tuple[int, Sequence[object] | None]],
    columns: Mapping[_Role, _Column],
    required: tuple[_Role, ...],
) -> tuple[list[_Station], dict[_Role, float]]:
    """Read station rows below the header.

    A row whose required cells are all blank or non-numeric (a units row, a note, a blank line) is
    skipped. A row with some but not all required cells numeric raises :class:`SurveyParseError`.
    Units written in a row between the header and the first station (e.g. ``"(ft)"``) apply to
    length columns whose header names no unit. Columns with no unit anywhere are taken as feet.

    Returns:
        The stations (values in source units) and the feet-per-unit factor of each length column.
    """
    units_row: dict[_Role, float] = {}
    stations: list[_Station] = []
    optional: tuple[_Role, ...] = tuple(r for r in columns if r not in required)
    for row_no, raw_row in numbered_rows:
        row: Sequence[object] = () if raw_row is None else raw_row
        cells = {role: _cell(row, columns[role].index) for role in required}
        values = {role: _parse_role(role, cell) for role, cell in cells.items()}
        missing = [role for role in required if values[role] is None]
        if len(missing) == len(required):
            if not stations:
                for role in _LENGTH_ROLES:
                    if role in columns and role not in units_row:
                        cell = _cell(row, columns[role].index)
                        factor = _ft_per_unit(_GROUP_RE.sub(r"\1", _text(cell)))
                        if factor is not None:
                            units_row[role] = factor
            continue
        if missing:
            role = missing[0]
            raise SurveyParseError(
                "incomplete survey station: expected a number",
                row_no=row_no,
                column=columns[role].header,
                value=_text(cells[role]),
            )
        for role in optional:
            values[role] = _parse_role(role, _cell(row, columns[role].index))
        stations.append(_Station(row_no=row_no, values=values))

    ft_per_unit: dict[_Role, float] = {}
    for role in _LENGTH_ROLES:
        if role in columns:
            header_unit = columns[role].ft_per_unit
            ft_per_unit[role] = header_unit if header_unit is not None else units_row.get(role, 1.0)
    return stations, ft_per_unit


def _check_md_order(stations: Sequence[_Station], md_column: _Column) -> None:
    previous: float | None = None
    for station in stations:
        md = station.values.get("md")
        if md is None:
            continue
        if previous is not None and md < previous:
            raise SurveyParseError(
                f"measured depth decreases (previous station {previous:g})",
                row_no=station.row_no,
                column=md_column.header,
                value=f"{md:g}",
            )
        previous = md


def parse_survey(
    rows: Iterable[Sequence[object] | None],
    *,
    datum_above_ground_ft: float = 0.0,
    max_header_rows: int = MAX_HEADER_SCAN_ROWS,
) -> Trajectory:
    """Build the well trajectory from a directional-survey table (GDR 1283).

    ``rows`` are cell rows as produced by a spreadsheet or CSV reader (for example openpyxl
    ``iter_rows(values_only=True)``). Row numbers in errors are 1-based positions in ``rows``.

    Header: the first row within ``max_header_rows`` that names either TVD + North + East or
    MD + inclination + azimuth. Matching ignores case, whitespace, punctuation and unit groups.
    Recognised names include ``MD`` / ``Measured Depth``; ``Inc`` / ``Incl`` / ``Inclination``;
    ``Az`` / ``Azi`` / ``Azimuth``; ``TVD`` / ``True Vertical Depth``; ``North`` / ``N`` / ``NS`` /
    ``N/S`` / ``+N/-S``; ``East`` / ``E`` / ``EW`` / ``E/W`` / ``+E/-W``. If a role appears in
    several columns, the first one is used.

    Positions:

    * If TVD, North and East columns are present, their values are used as reported (offsets from
      the wellhead). MD, when present, fills ``md_ft``.
    * Otherwise positions are computed from MD, inclination and azimuth with
      :func:`minimum_curvature`, starting at the wellhead. If the first station is below the
      survey datum (MD > 0), a tie-in station at MD 0 (vertical, at the wellhead) is prepended and
      returned as the first point.

    Units: lengths are feet unless the header (``"MD (m)"``, ``"TVD [ft]"``, ``"MD m"``) or a units
    row directly below it names metres; metres are converted to feet. Angles are degrees.
    North/East cells may carry a direction letter (``"12.5 S"`` is -12.5 ft North).

    Args:
        rows: Survey sheet rows.
        datum_above_ground_ft: Height of the survey's depth datum (e.g. rig kelly bushing) above
            ground level at the wellhead. It is subtracted from TVD so ``depth_tvd_ft`` is below
            ground level, as in the GES frame. ``md_ft`` stays as reported (along-hole from the
            datum). Default 0 (survey depths already referenced to ground level).
        max_header_rows: Number of leading rows searched for the header.

    Returns:
        A :class:`Trajectory` labelled ``"GDR 1283 survey"`` with at least 2 points, in well order.

    Raises:
        SurveyParseError: No header row; a station row with some required cells missing or
            non-numeric; measured depth decreasing or negative; inclination outside [0°, 180°];
            fewer than 2 resulting points.
        ValueError: ``datum_above_ground_ft`` is not finite or ``max_header_rows`` < 1.
    """
    if not math.isfinite(datum_above_ground_ft):
        raise ValueError(f"datum_above_ground_ft must be finite, got {datum_above_ground_ft!r}")
    if max_header_rows < 1:
        raise ValueError(f"max_header_rows must be >= 1, got {max_header_rows!r}")

    numbered = enumerate(iter(rows), start=1)
    columns: dict[_Role, _Column] | None = None
    for row_no, row in numbered:
        candidate = _header_columns(() if row is None else row)
        has_positions = all(r in candidate for r in _POSITION_ROLES)
        if has_positions or all(r in candidate for r in _ANGLE_ROLES):
            columns = candidate
            break
        if row_no >= max_header_rows:
            break
    if columns is None:
        raise SurveyParseError(
            "no survey header row naming TVD/North/East or MD/inclination/azimuth "
            f"in the first {max_header_rows} rows"
        )

    use_positions = all(r in columns for r in _POSITION_ROLES)
    required = _POSITION_ROLES if use_positions else _ANGLE_ROLES
    stations, ft_per_unit = _read_stations(numbered, columns, required)
    if "md" in columns:
        _check_md_order(stations, columns["md"])

    if use_positions:
        points = [
            WellTrajectoryPoint(
                x_ft=_req(s, "east") * ft_per_unit["east"],
                y_ft=_req(s, "north") * ft_per_unit["north"],
                depth_tvd_ft=_req(s, "tvd") * ft_per_unit["tvd"] - datum_above_ground_ft,
                md_ft=None if s.values.get("md") is None else _req(s, "md") * ft_per_unit["md"],
            )
            for s in stations
        ]
    else:
        points = _points_by_minimum_curvature(
            stations, columns, ft_per_unit["md"], datum_above_ground_ft
        )

    if len(points) < 2:
        raise SurveyParseError(
            f"survey yields {len(points)} trajectory point(s); at least 2 are needed"
        )
    return Trajectory(points=tuple(points), source=SOURCE_SURVEY)


def _req(station: _Station, role: _Role) -> float:
    value = station.values[role]
    assert value is not None  # guaranteed by _read_stations for required roles
    return value


def _points_by_minimum_curvature(
    stations: Sequence[_Station],
    columns: Mapping[_Role, _Column],
    ft_per_md_unit: float,
    datum_above_ground_ft: float,
) -> list[WellTrajectoryPoint]:
    for s in stations:
        md, inc = _req(s, "md"), _req(s, "inc")
        if md < 0.0:
            raise SurveyParseError(
                "measured depth is negative",
                row_no=s.row_no,
                column=columns["md"].header,
                value=f"{md:g}",
            )
        if not 0.0 <= inc <= 180.0:
            raise SurveyParseError(
                "inclination outside [0, 180] degrees",
                row_no=s.row_no,
                column=columns["inc"].header,
                value=f"{inc:g}",
            )

    md_ft = np.array([_req(s, "md") for s in stations], dtype=float) * ft_per_md_unit
    inc_deg = np.array([_req(s, "inc") for s in stations], dtype=float)
    azi_deg = np.mod(np.array([_req(s, "azi") for s in stations], dtype=float), 360.0)
    if md_ft[0] > 0.0:  # tie in at the wellhead: MD 0, vertical
        md_ft = np.concatenate(([0.0], md_ft))
        inc_deg = np.concatenate(([0.0], inc_deg))
        azi_deg = np.concatenate(([azi_deg[0]], azi_deg))

    try:
        east_ft, north_ft, tvd_ft = minimum_curvature(md_ft, inc_deg, azi_deg)
    except ValueError as exc:
        raise SurveyParseError(str(exc)) from exc

    return [
        WellTrajectoryPoint(
            x_ft=float(east_ft[i]),
            y_ft=float(north_ft[i]),
            depth_tvd_ft=float(tvd_ft[i]) - datum_above_ground_ft,
            md_ft=float(md_ft[i]),
        )
        for i in range(md_ft.size)
    ]


def minimum_curvature(
    md_ft: npt.ArrayLike,
    inc_deg: npt.ArrayLike,
    azi_deg: npt.ArrayLike,
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Station positions from measured depth, inclination and azimuth (minimum-curvature method).

    Each course between stations 1 and 2 is a circular arc. With inclinations ``I`` and azimuths
    ``A`` in radians, the dogleg ``β`` satisfies
    ``sin²(β/2) = sin²((I2 − I1)/2) + sin I1 · sin I2 · sin²((A2 − A1)/2)`` (the haversine form of
    ``cos β = cos(I2 − I1) − sin I1 sin I2 (1 − cos(A2 − A1))``, stable for small ``β``). With the
    ratio factor ``RF = (2/β) · tan(β/2)`` (``1 + β²/12`` for tiny ``β``) and ``ΔMD = MD2 − MD1``:

    * ``ΔN = ΔMD/2 · (sin I1 cos A1 + sin I2 cos A2) · RF``
    * ``ΔE = ΔMD/2 · (sin I1 sin A1 + sin I2 sin A2) · RF``
    * ``ΔTVD = ΔMD/2 · (cos I1 + cos I2) · RF``

    Args:
        md_ft: Measured depth of each station, ft, non-decreasing.
        inc_deg: Inclination from vertical, degrees in [0, 180].
        azi_deg: Azimuth clockwise from North, degrees (any finite value; used through sin/cos).

    Returns:
        ``(east_ft, north_ft, tvd_ft)``: offsets of every station from the first station, ft
        (TVD positive down). Arrays have the length of the inputs.

    Raises:
        ValueError: Inputs are not 1-D arrays of equal, non-zero length; a value is not finite;
            MD decreases; an inclination is outside [0°, 180°]; or two adjacent stations point in
            opposite directions (dogleg of 180°, where the arc is undefined).
    """
    md = np.asarray(md_ft, dtype=float)
    inc_d = np.asarray(inc_deg, dtype=float)
    azi_d = np.asarray(azi_deg, dtype=float)
    if md.ndim != 1 or inc_d.shape != md.shape or azi_d.shape != md.shape:
        raise ValueError(
            f"md_ft, inc_deg and azi_deg must be 1-D with equal length, got shapes "
            f"{md.shape}, {inc_d.shape}, {azi_d.shape}"
        )
    if md.size == 0:
        raise ValueError("at least one survey station is required")
    if not (np.all(np.isfinite(md)) and np.all(np.isfinite(inc_d)) and np.all(np.isfinite(azi_d))):
        raise ValueError("survey stations must be finite")
    d_md = np.diff(md)
    if np.any(d_md < 0.0):
        i = int(np.argmax(d_md < 0.0))
        raise ValueError(f"measured depth decreases between stations {i} and {i + 1}")
    if np.any((inc_d < 0.0) | (inc_d > 180.0)):
        i = int(np.argmax((inc_d < 0.0) | (inc_d > 180.0)))
        raise ValueError(f"inclination of station {i} is outside [0, 180] degrees: {inc_d[i]:g}")

    inc = deg_to_rad(inc_d)
    azi = deg_to_rad(azi_d)
    i1, i2 = inc[:-1], inc[1:]
    a1, a2 = azi[:-1], azi[1:]
    hav = np.sin((i2 - i1) / 2.0) ** 2 + np.sin(i1) * np.sin(i2) * np.sin((a2 - a1) / 2.0) ** 2
    dogleg = 2.0 * np.arcsin(np.sqrt(np.clip(hav, 0.0, 1.0)))
    if np.any(dogleg > math.pi - 1e-6):
        i = int(np.argmax(dogleg > math.pi - 1e-6))
        raise ValueError(f"dogleg of 180 degrees between stations {i} and {i + 1} is undefined")

    ratio = np.ones_like(dogleg)
    curved = dogleg > 1e-4
    ratio[curved] = 2.0 / dogleg[curved] * np.tan(dogleg[curved] / 2.0)
    ratio[~curved] = 1.0 + dogleg[~curved] ** 2 / 12.0  # series of (2/β) tan(β/2)

    half = 0.5 * d_md * ratio
    d_north = half * (np.sin(i1) * np.cos(a1) + np.sin(i2) * np.cos(a2))
    d_east = half * (np.sin(i1) * np.sin(a1) + np.sin(i2) * np.sin(a2))
    d_tvd = half * (np.cos(i1) + np.cos(i2))

    start = np.zeros(1)
    east_ft = np.concatenate((start, np.cumsum(d_east)))
    north_ft = np.concatenate((start, np.cumsum(d_north)))
    tvd_ft = np.concatenate((start, np.cumsum(d_tvd)))
    return east_ft, north_ft, tvd_ft


# ---- Check-shot fallback ------------------------------------------------------------------------


def trajectory_from_check_shots(events: Iterable[SeismicEvent]) -> Trajectory:
    """Fallback trajectory from the catalogue's located check shots, for when the survey is absent.

    Check shots (``L2 Check``, tier ``check_shot``) are fired from inside the well, so their
    located positions lie on the well path. Only check shots with all three coordinates are used.
    Points are ordered by depth ascending (ties broken by origin time, then East, then North, so
    the order is deterministic); ``md_ft`` is ``None``. No wellhead point is added.

    The April 2022 GES catalogue holds one check shot per stage, all in the deviated section, so
    pass the events of every stage: the result is a short segment near the stimulated interval,
    not the full well path.

    Args:
        events: Catalogue events of any tier; non-check-shot events are ignored.

    Returns:
        A :class:`Trajectory` labelled ``"check_shot_fallback"``; empty when no located check shot
        is present.
    """
    located = [
        (e.depth_tvd_ft, e.origin_utc, e.x_ft, e.y_ft)
        for e in events
        if e.quality == QualityTier.check_shot
        and e.x_ft is not None
        and e.y_ft is not None
        and e.depth_tvd_ft is not None
    ]
    located.sort()
    return Trajectory(
        points=tuple(
            WellTrajectoryPoint(x_ft=x_ft, y_ft=y_ft, depth_tvd_ft=depth_tvd_ft)
            for depth_tvd_ft, _, x_ft, y_ft in located
        ),
        source=SOURCE_CHECK_SHOT_FALLBACK,
    )
