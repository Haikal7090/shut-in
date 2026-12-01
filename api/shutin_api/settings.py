"""Where the API finds its config and data, and which browser origins may call it.

Resolved once in :func:`shutin_api.main.create_app` from arguments, then environment variables,
then defaults:

========================  ==========================================  ==============================
Setting                   Environment variable                        Default
========================  ==========================================  ==============================
config directory          ``SHUTIN_CONFIG_DIR``                       ``config`` (repo root)
processed-slice directory ``SHUTIN_DATA_DIR``                         ``data/processed`` (repo root)
CORS origins              ``SHUTIN_CORS_ORIGINS`` (comma-separated)   local Vite dev server origins
========================  ==========================================  ==============================

Relative directories are resolved against the **repository root**, found from this file's
location (``api/shutin_api/settings.py`` -> two levels up). That works for an editable install
(``pip install -e api``). For a non-editable install (e.g. inside a container image) the package
lives in ``site-packages``, so set both directory variables to absolute paths there.

``SHUTIN_CORS_ORIGINS`` set to an empty string disables cross-origin access; ``*`` allows any
origin (credentials are never allowed, so this is safe for the public, login-free demo).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "APP_CONFIG_FILE",
    "CORS_ORIGINS_ENV",
    "CONFIG_DIR_ENV",
    "DATA_DIR_ENV",
    "DEFAULT_CORS_ORIGINS",
    "REPO_ROOT",
    "STRESS_CONFIG_FILE",
    "ApiSettings",
    "resolve_settings",
]

REPO_ROOT = Path(__file__).resolve().parents[2]
"""Repository root for an editable install: ``api/shutin_api/`` -> ``api/`` -> repo root."""

CONFIG_DIR_ENV = "SHUTIN_CONFIG_DIR"
DATA_DIR_ENV = "SHUTIN_DATA_DIR"
CORS_ORIGINS_ENV = "SHUTIN_CORS_ORIGINS"

DEFAULT_CONFIG_DIR = "config"
DEFAULT_DATA_DIR = "data/processed"
DEFAULT_CORS_ORIGINS: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

APP_CONFIG_FILE = "app.yaml"
STRESS_CONFIG_FILE = "stress_state.yaml"


@dataclass(frozen=True, slots=True)
class ApiSettings:
    """Resolved locations and CORS origins (absolute paths)."""

    config_dir: Path
    data_dir: Path
    cors_origins: tuple[str, ...]

    @property
    def app_config_path(self) -> Path:
        return self.config_dir / APP_CONFIG_FILE

    @property
    def stress_config_path(self) -> Path:
        return self.config_dir / STRESS_CONFIG_FILE


def _resolve_dir(value: str | os.PathLike[str]) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (REPO_ROOT / path).resolve()


def _parse_origins(raw: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(part.strip().rstrip("/") for part in raw.split(",") if part.strip()))


def resolve_settings(
    *,
    config_dir: str | os.PathLike[str] | None = None,
    data_dir: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> ApiSettings:
    """Resolve settings: explicit argument, then environment variable, then default.

    Args:
        config_dir: Directory holding ``app.yaml`` and ``stress_state.yaml``.
        data_dir: Directory holding the processed ``stage{N}/`` slices.
        env: Environment mapping to read (default ``os.environ``); tests pass a dict.
    """
    env = os.environ if env is None else env
    raw_origins = env.get(CORS_ORIGINS_ENV)
    origins = DEFAULT_CORS_ORIGINS if raw_origins is None else _parse_origins(raw_origins)
    return ApiSettings(
        config_dir=_resolve_dir(config_dir or env.get(CONFIG_DIR_ENV) or DEFAULT_CONFIG_DIR),
        data_dir=_resolve_dir(data_dir or env.get(DATA_DIR_ENV) or DEFAULT_DATA_DIR),
        cors_origins=origins,
    )
