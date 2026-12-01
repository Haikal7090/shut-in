#!/usr/bin/env python3
"""Export the SHUT-IN API's OpenAPI schema to ``web/openapi.json``.

The frontend's TypeScript contract types are generated from this file
(``openapi-typescript openapi.json -o src/types/api.d.ts``, wired as ``npm run gen:types`` in
``web/``), so the Pydantic models in ``shutin_core/schemas.py`` stay the single source of truth
(tech.md rule 2, Requirement 10.3). Re-run the script whenever a route or a schema changes::

    python api/scripts/export_openapi.py            # write web/openapi.json
    python api/scripts/export_openapi.py --check    # exit 1 if web/openapi.json is stale

It needs ``shutin_core`` and ``shutin_api`` installed (``pip install -e core[ingest] -e api``) but
no config or stage data: the schema comes from :func:`shutin_api.main.create_app` without entering
the app's lifespan, which is where config and the processed slices are loaded.

The output is deterministic: keys sorted at every level, two-space indent, UTF-8 without ASCII
escaping (``σhmin``, ``ΔCFS`` stay readable), LF line endings and a final newline. The schema
holds no timestamps or machine-specific values, so the same code always yields the same bytes.
An unchanged file is not rewritten, so file watchers and save hooks do not loop.

Exit codes:
    0  written, or already up to date
    1  ``--check``: the file is missing or differs from the current schema (nothing written)
    2  bad arguments, or ``shutin_api`` cannot be imported
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DEFAULT_OUT: Final[Path] = REPO_ROOT / "web" / "openapi.json"


def build_schema() -> dict[str, Any]:
    """The OpenAPI document of a freshly built app. Loads no config or stage data."""
    from shutin_api.main import create_app

    return create_app().openapi()


def render(schema: dict[str, Any]) -> str:
    """Serialize ``schema`` deterministically (sorted keys, LF, trailing newline)."""
    return json.dumps(schema, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _display(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Write the SHUT-IN API's OpenAPI schema (sorted keys) for TypeScript type generation."
        ),
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help=f"output file (default: {_display(DEFAULT_OUT)})",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="write nothing; exit 1 if the output file is missing or differs from the current schema",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out: Path = args.out

    try:
        schema = build_schema()
    except ImportError as exc:
        print(
            f"error: cannot import the API ({exc}). Install it with "
            "`pip install -e core[ingest] -e api`.",
            file=sys.stderr,
        )
        return 2

    data = render(schema).encode("utf-8")
    current = out.read_bytes() if out.is_file() else None
    n_paths = len(schema.get("paths", {}))
    n_schemas = len(schema.get("components", {}).get("schemas", {}))
    summary = f"{n_paths} paths, {n_schemas} schemas"

    if args.check:
        if current == data:
            print(f"{_display(out)} is up to date ({summary})")
            return 0
        state = "is missing" if current is None else "is out of date"
        out_arg = "" if out.resolve() == DEFAULT_OUT else f" --out {out}"
        print(
            f"{_display(out)} {state}; regenerate it with "
            f"`python api/scripts/export_openapi.py{out_arg}`",
            file=sys.stderr,
        )
        return 1

    if current == data:
        print(f"{_display(out)} is up to date ({summary})")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)  # bytes, so no newline translation on Windows
    print(f"wrote {_display(out)} ({summary})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
