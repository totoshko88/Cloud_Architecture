"""Guards for the steering layout: ``diagram-lint.md`` plus its rule-detail files.

``diagram-lint.md`` keeps the authoritative tables (every parser reads only those);
the per-rule prose lives in ``diagram-lint-detail-*.md``. These tests keep the split
from regrowing or losing a rule (research/41, section 1.5, items 1-3, 5-7).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from rule_engine.ruleset import parse_rule_table, read_rule_table_text

_REPO = Path(__file__).resolve().parents[1]
_STEERING = _REPO / ".kiro" / "steering"
_ROOT = _STEERING / "diagram-lint.md"
_DETAIL = sorted(_STEERING.glob("diagram-lint-detail-*.md"))
_FAMILIES = ("class", "content", "layout", "routing", "scope")

#: Bullets whose lead is not one rule id (headings of a note or a rule family).
_NON_RULE_LEADS = {"Label-aware geometry", "Marker border clearance"}
#: Backticked words in a bullet lead that are not rule ids (class names).
_NON_RULE_IDS = {"topology", "comparison", "flow", "landscape"}
#: Rule ids that legitimately carry a second, supplementary detail bullet.
_SUPPLEMENTED = {
    "container-padding",
    "exit-thirds",
    "entry-thirds",
    "overlay-legend-coverage",
    "collinear-edges",
}
_BULLET_RE = re.compile(r"^- \*\*(.+?)\*\*", re.M)


def _frontmatter(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8").splitlines()
    end = lines.index("---", 1)
    return yaml.safe_load("\n".join(lines[1:end])) or {}


def _lead_ids(lead: str) -> list[str]:
    """Rule ids named in the bold lead of a detail bullet."""
    return [i for i in re.findall(r"`([a-z][a-z0-9\-]*)`", lead) if i not in _NON_RULE_IDS]


def _detail_bullets() -> list[tuple[str, str]]:
    out = []
    for path in _DETAIL:
        if path.name.endswith("-class.md"):  # class rules are prose bullets, not rule ids
            continue
        for m in _BULLET_RE.finditer(path.read_text(encoding="utf-8")):
            out.append((path.name, m.group(1)))
    return out


def _table_ids() -> set[str]:
    return set(parse_rule_table(read_rule_table_text(_ROOT)))


def test_detail_files_exist_for_every_family():
    assert [p.name for p in _DETAIL] == [f"diagram-lint-detail-{f}.md" for f in _FAMILIES]


def _rules_section() -> str:
    text = _ROOT.read_text(encoding="utf-8")
    return text[text.index("## Lint Rules") : text.index("## Severity by Class")]


def test_class_table_lives_in_class_detail_file():
    assert "| `node-count` |" not in _ROOT.read_text(encoding="utf-8").split("## Severity by Class")[1]
    cls = (_STEERING / "diagram-lint-detail-class.md").read_text(encoding="utf-8")
    assert "## Diagram Class (flow vs landscape)" in cls and "| `node-count` |" in cls


def test_root_keeps_tables_and_drops_detail_bullets():
    text = _ROOT.read_text(encoding="utf-8")
    for heading in ("## Lint Rules", "## Severity by Class", "### Rule Detail"):
        assert heading in text
    detail = _rules_section().split("### Rule Detail")[1]
    assert not _BULLET_RE.search(detail), (
        "per-rule detail bullets belong in diagram-lint-detail-*.md"
    )


def test_table_rule_ids_are_unique():
    rows = re.findall(r"^\| `([a-z][a-z0-9\-]*)` \|", _rules_section(), re.M)
    dup = sorted({r for r in rows if rows.count(r) > 1})
    assert not dup, f"rule rows repeated in the Lint Rules table: {dup}"


def test_every_detail_bullet_names_a_table_rule():
    table = _table_ids()
    bad = []
    for fname, lead in _detail_bullets():
        if lead.split(" (")[0].strip("`") in _NON_RULE_LEADS or lead in _NON_RULE_LEADS:
            continue
        ids = _lead_ids(lead)
        if not ids or not any(i in table or i.split("-")[0] == "slide" for i in ids):
            bad.append((fname, lead[:60]))
    assert not bad, f"detail bullets that name no rule from the table: {bad}"


def test_detail_bullets_are_unique_per_rule():
    seen: dict[str, int] = {}
    for _fname, lead in _detail_bullets():
        ids = _lead_ids(lead)
        if (
            len(ids) == 1
            and lead.startswith(f"`{ids[0]}`")
            and " " not in lead.split("(")[0].strip("` ")
        ):
            seen[ids[0]] = seen.get(ids[0], 0) + 1
    over = {k: v for k, v in seen.items() if v > 1 and k not in _SUPPLEMENTED}
    assert not over, f"rules with more than one detail bullet: {over}"


def test_each_detail_file_has_valid_auto_frontmatter():
    for path in _DETAIL:
        meta = _frontmatter(path)
        assert meta.get("inclusion") == "auto"
        assert meta.get("name") == path.stem
        assert meta.get("description")


def test_steering_dir_is_flat():
    assert not [p for p in _STEERING.iterdir() if p.is_dir()]


def test_size_budget():
    # diagram-standards.md is split too (tests/test_steering_standards_split.py budgets it).
    assert _ROOT.stat().st_size <= 50_000  # keep >= 3 KB spare; a new rule row goes in, prose goes to a detail file
    for path in _DETAIL:
        assert path.stat().st_size <= 32_000, path.name


def test_root_pointer_table_lists_every_detail_file():
    text = _ROOT.read_text(encoding="utf-8")
    for path in _DETAIL:
        assert f"`{path.name}`" in text


def test_steering_cross_references_resolve():
    names = {p.name for p in _STEERING.glob("*.md")}
    pat = re.compile(r"`((?:diagram|provider|asset|inventory|kb)-[a-z\-]+\.md)`")
    missing = []
    for path in _STEERING.glob("*.md"):
        for ref in pat.findall(path.read_text(encoding="utf-8")):
            if ref not in names:
                missing.append((path.name, ref))
    assert not missing, missing


@pytest.mark.parametrize("family", ("content", "layout", "routing"))
def test_detail_file_is_not_empty(family: str):
    assert (_STEERING / f"diagram-lint-detail-{family}.md").read_text(encoding="utf-8").count(
        "\n- **"
    ) >= 10
