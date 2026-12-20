"""Guards for the ``diagram-standards`` split (1.25.0, docs only, no behaviour change).

``diagram-standards.md`` (about 158 KB) became a short always-on core (index plus the
Quick Checklist) and six ``diagram-standards-*.md`` part files. The text moved
verbatim. The structural tests below stay on; the verbatim check needs the pre-split
file from git history and skips when that commit is not in the checkout.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_STEERING = _REPO / ".kiro" / "steering"
_CORE = _STEERING / "diagram-standards.md"
#: Reading order of the original file: the parts, then the Quick Checklist kept in the core.
_PARTS = ["types", "content", "routing", "layout", "geometry", "live"]
_PART_FILES = [_STEERING / f"diagram-standards-{p}.md" for p in _PARTS]
#: The commit that still holds the unsplit file.
_BASE = "05b48ab8adf130e962ac6b193ac9d1b076fce12e"
_PART_BUDGET = 34_000
_CORE_BUDGET = 12_000


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").split("\n")


def _h2(lines: list[str]) -> list[str]:
    """``## `` headings outside code fences."""
    out, fenced = [], False
    for line in lines:
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("## "):
            out.append(line[3:])
    return out


def test_core_is_small_and_always_on():
    assert _CORE.stat().st_size <= _CORE_BUDGET
    assert _lines(_CORE)[:3] == ["---", "inclusion: always", "---"]
    assert _h2(_lines(_CORE)) == ["Index of the parts", "Quick Checklist"]


@pytest.mark.parametrize("path", _PART_FILES, ids=lambda p: p.name)
def test_part_is_auto_and_within_budget(path: Path):
    lines = _lines(path)
    assert lines[:2] == ["---", "inclusion: auto"]
    assert lines[2] == f"name: {path.stem}"
    assert lines[3].startswith("description: ")
    assert path.stat().st_size <= _PART_BUDGET, path.name


def test_index_row_lists_every_section_of_its_part():
    rows = {
        line.split("`")[1]: line
        for line in _lines(_CORE)
        if line.startswith("| `diagram-standards-")
    }
    assert sorted(rows) == sorted(p.name for p in _PART_FILES)
    for path in _PART_FILES:
        for heading in _h2(_lines(path)):
            assert heading in rows[path.name], (path.name, heading)


def test_no_section_heading_is_duplicated_across_files():
    seen: dict[str, str] = {}
    for path in [_CORE, *_PART_FILES]:
        for heading in _h2(_lines(path)):
            assert heading not in seen, (heading, seen[heading], path.name)
            seen[heading] = path.name


def test_parts_concatenate_to_the_original_text():
    try:
        original = subprocess.run(
            ["git", "show", f"{_BASE}:.kiro/steering/diagram-standards.md"],
            cwd=_REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split("\n")
    except (subprocess.CalledProcessError, FileNotFoundError):
        pytest.skip("pre-split commit not available in this checkout")
    core = _lines(_CORE)
    checklist_at = core.index("## Quick Checklist")
    index_at = core.index("## Index of the parts")
    new: list[str] = core[:index_at]
    for path in _PART_FILES:
        new += _lines(path)
    new += core[checklist_at:]
    # Every original non-blank line must appear, in order, in the new reading order.
    new_nonblank = [x for x in new if x.strip()]
    pos = 0
    missing = []
    for line in (x for x in original if x.strip()):
        try:
            pos = new_nonblank.index(line, pos) + 1
        except ValueError:
            missing.append(line[:80])
    assert not missing, missing
    original_nonblank = [x for x in original if x.strip()]
    # Only part headers (frontmatter, title, pointer) and the index were added.
    assert len(new_nonblank) - len(original_nonblank) <= 60
