"""Application-config loading: ``config/app.yaml`` -> :class:`~shutin_core.schemas.AppConfig`.

Validation and file reading are kept apart so the core stays pure:

* :func:`load_app_config` takes an already-parsed mapping and validates it. It does no I/O, so
  tests and property strategies can feed it plain dicts.
* :func:`read_yaml` is the only function here that touches the file system. Scripts and adapters
  (FastAPI, MCP server) call it at startup and pass the result on; core modules never call it.
* :func:`traffic_light_config` converts the strict ``traffic_light`` block into the
  :class:`~shutin_core.schemas.TrafficLightConfig` model that the traffic-light code consumes.

Typical use in an adapter::

    app_cfg = load_app_config(read_yaml("config/app.yaml"))
    tl_cfg = traffic_light_config(app_cfg)

``read_yaml`` is generic: adapters also use it to read ``config/stress_state.yaml`` before passing
the mapping to ``geomech.stress.load_stress_state``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from shutin_core.schemas import AppConfig, TrafficLightConfig

__all__ = ["load_app_config", "read_yaml", "traffic_light_config"]


def load_app_config(cfg: Mapping[str, Any]) -> AppConfig:
    """Validate a parsed ``config/app.yaml`` mapping into an :class:`AppConfig`.

    Pure: no file access and no defaults. Every block and key in ``config/app.yaml`` is required,
    unknown keys are rejected, and the block-level checks in ``schemas.py`` apply (for example
    ``yellow_mw < red_mw`` and a demo start for ``default_stage``).

    Args:
        cfg: The top-level mapping, as returned by :func:`read_yaml`. It is not modified.

    Returns:
        The validated, frozen application config.

    Raises:
        pydantic.ValidationError: A key is missing, unknown, of the wrong type or out of range.
            Each error's ``loc`` gives the dotted key path (e.g. ``traffic_light.red_mw``).
    """
    return AppConfig.model_validate(cfg)


def read_yaml(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Read a YAML config file whose top level is a mapping.

    For scripts and adapters only; core modules take already-parsed mappings. Uses
    ``yaml.safe_load`` (no arbitrary object construction) and reads the file as UTF-8 so
    non-ASCII comments (``°``, ``σ``) parse the same on every platform.

    Args:
        path: Path to the YAML file.

    Returns:
        The parsed top-level mapping.

    Raises:
        OSError: The file cannot be opened.
        yaml.YAMLError: The file is not valid YAML.
        ValueError: The file is empty or its top level is not a mapping. The message names the
            file, not its full path.
    """
    file_path = Path(path)
    with file_path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict):
        found = "an empty document" if data is None else type(data).__name__
        raise ValueError(f"{file_path.name}: expected a mapping at the top level, found {found}")
    return data


def traffic_light_config(app_cfg: AppConfig) -> TrafficLightConfig:
    """Build the traffic-light model from the validated ``traffic_light`` config block.

    The fields are copied explicitly, so every value comes from ``config/app.yaml`` and none of
    the ``TrafficLightConfig`` defaults is used.

    Args:
        app_cfg: The validated application config.

    Returns:
        The thresholds (training / calibration settings, not regulatory limits), trailing window
        length and low-confidence gate used by ``traffic_light.level_at``.
    """
    tl = app_cfg.traffic_light
    return TrafficLightConfig(
        yellow_mw=tl.yellow_mw,
        red_mw=tl.red_mw,
        window_minutes=tl.window_minutes,
        include_low_confidence=tl.include_low_confidence,
    )
