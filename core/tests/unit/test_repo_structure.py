"""Repository contents required for the submission (Requirement 10.4).

The repository must contain ``/.kiro`` (committed, never git-ignored), an MIT ``LICENSE`` and a
README with run instructions. The README checks match exact headings: renaming a heading in
``README.md`` means updating the constants below.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]  # core/tests/unit/ -> core/tests/ -> core/ -> root

RUN_SECTION = "Run it locally"
RUN_STEPS = ("Install the Python packages", "Run the backend", "Run the frontend")
REQUIRED_SECTIONS = (
    "What SHUT-IN is",
    RUN_SECTION,
    "Rebuild the demo slices from raw data",
    "Run the tests",
    "Register the MCP server in Kiro",
    "Dataset credits",
)

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = ("```", "~~~")


def _readme() -> str:
    return (REPO_ROOT / "README.md").read_text(encoding="utf-8")


def _sections(markdown: str, level: int) -> dict[str, str]:
    """Body of each heading of ``level``, up to the next heading of the same or a higher level.

    Lines inside fenced code blocks are never headings (``# macOS / Linux`` in a shell block is a
    comment).
    """
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    in_fence = False
    for line in markdown.splitlines():
        if line.lstrip().startswith(_FENCE):
            in_fence = not in_fence
        match = None if in_fence else _HEADING.match(line)
        if match is not None and len(match.group(1)) <= level:
            is_target = len(match.group(1)) == level
            current = sections.setdefault(match.group(2), []) if is_target else None
            continue
        if current is not None:
            current.append(line)
    return {title: "\n".join(lines) for title, lines in sections.items()}


def test_kiro_directory_holds_steering_and_specs() -> None:
    kiro = REPO_ROOT / ".kiro"
    assert kiro.is_dir(), f"{kiro} is missing"
    assert any((kiro / "steering").glob("*.md")), "no steering file in .kiro/steering/"
    assert any((kiro / "specs").glob("*/requirements.md")), "no spec in .kiro/specs/"


def test_kiro_directory_is_not_git_ignored() -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    paths = [".kiro", ".kiro/steering/product.md", ".kiro/specs/shut-in-core/tasks.md"]
    # --no-index checks the ignore rules themselves, so already-tracked files are tested too.
    # Exit code: 0 = at least one path ignored, 1 = none ignored, 128 = error (e.g. no work tree).
    result = subprocess.run(
        [git, "check-ignore", "--no-index", "--verbose", *paths],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode == 128:
        pytest.skip(f"not a git work tree: {result.stderr.strip()}")
    assert result.returncode == 1, f".kiro must never be git-ignored:\n{result.stdout}"


def test_license_is_mit() -> None:
    text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.lstrip().splitlines()[0].strip() == "MIT License"
    assert "Permission is hereby granted, free of charge" in text


def test_readme_has_every_required_section() -> None:
    sections = _sections(_readme(), level=2)
    missing = [title for title in REQUIRED_SECTIONS if title not in sections]
    assert not missing, f"README.md lacks the sections {missing}"


def test_readme_run_section_covers_install_backend_and_frontend() -> None:
    run = _sections(_readme(), level=2).get(RUN_SECTION)
    assert run is not None, f"README.md lacks '## {RUN_SECTION}'"
    steps = _sections(run, level=3)
    missing = [title for title in RUN_STEPS if title not in steps]
    assert not missing, f"'## {RUN_SECTION}' lacks the steps {missing}"
    assert 'pip install -e "core[dev,ingest]"' in steps["Install the Python packages"]
    assert "uvicorn shutin_api.main:create_app --factory" in steps["Run the backend"]
    assert "npm run dev" in steps["Run the frontend"]


def test_readme_commands_point_at_real_entry_points() -> None:
    readme = _readme()
    package = json.loads((REPO_ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    used = set(re.findall(r"npm (?:--prefix web )?run ([\w:-]+)", readme))
    assert used, "README.md names no npm script"
    unknown = sorted(used - set(package["scripts"]))
    assert not unknown, f"README.md names npm scripts missing from web/package.json: {unknown}"
    for command, path in (
        ("python core/scripts/build_demo_slices.py", "core/scripts/build_demo_slices.py"),
        ("python -m shutin_mcp", "mcp_server/shutin_mcp/__main__.py"),
        ("shutin_api.main:create_app", "api/shutin_api/main.py"),
    ):
        assert command in readme, f"README.md lacks `{command}`"
        assert (REPO_ROOT / path).is_file(), f"{path} named by the README is missing"
