"""1.21.0 (FB-HM5-1): ``design_time: true`` companion key relaxes the title only."""
from __future__ import annotations

from pathlib import Path

import pytest

from rule_engine import diagram_layout as dl
from rule_engine.cli import DESIGN_TITLE_RE, TITLE_RE, parse_artifacts
from rule_engine.linter import lint

_LAMBDA = dl.builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;"
    "fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"
)
_DESIGN = "aws payments | 2026-12-01 | v1"


def _write(tmp_path: Path, title: str, design_time: str | None) -> Path:
    nodes = [dl.Node("a", "api", 120, 150, render=_LAMBDA)]
    text = dl.build_diagram(
        diagram_id="t", diagram_name="t", title=title, boundaries=[], nodes=nodes,
        edges=[], flow_lines=["Flow"], legend_x=400,
        legend_lines=list(dl.legend_lines_for([])), page_w=900, page_h=400,
    )
    path = tmp_path / "01-t.drawio"
    path.write_text(text, encoding="utf-8")
    fm = "id: x\ntitle: x\n" + (f"design_time: {design_time}\n" if design_time else "")
    (tmp_path / "01-t.diagram.md").write_text(f"---\n{fm}---\n\n# x\n", encoding="utf-8")
    return path


def _title_findings(path: Path):
    (art,) = parse_artifacts(str(path))
    return [f for f in lint(art)["findings"] if f["rule"] == "title-versioned"]


def test_design_time_title_without_boundary_passes(tmp_path):
    assert _title_findings(_write(tmp_path, _DESIGN, "true")) == []


def test_design_time_accepts_full_form_and_multiword_region(tmp_path):
    t = "aws payments — design target / customer region (parameter) | 2026-12-01 | v2"
    assert _title_findings(_write(tmp_path, t, "true")) == []


def test_same_title_without_the_key_still_warns(tmp_path):
    assert len(_title_findings(_write(tmp_path, _DESIGN, None))) == 1
    assert len(_title_findings(_write(tmp_path, _DESIGN, "false"))) == 1


@pytest.mark.parametrize("title", [
    "aws payments | v1",                      # no date
    "aws payments | 2026-12-01",              # no version
    "aws payments | 2026-13-45 | v1",         # not a calendar date
    "aws payments | 2026-12-01 | v0",         # version must be positive
])
def test_design_time_still_requires_date_and_version(tmp_path, title):
    assert len(_title_findings(_write(tmp_path, title, "true"))) == 1


def test_live_title_regex_is_not_relaxed():
    assert TITLE_RE.match(_DESIGN) is None
    assert DESIGN_TITLE_RE.match(_DESIGN)
