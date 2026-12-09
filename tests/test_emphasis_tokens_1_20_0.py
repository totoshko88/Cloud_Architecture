"""Emphasis tokens, dimmed standby and the neutral lane kind (FB-23, FB-09; 1.20.0, opt-in)."""

from __future__ import annotations

import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import diagram_layout as dl
from rule_engine.cli import parse_artifacts
from rule_engine.constants import NEUTRAL_CONTAINER_KINDS, is_boundary_container_style
from rule_engine.linter import lint

_ICON = dl.builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;"
    "fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"
)
_TITLE = "lab figure | 2026-10-19 | v1"
_DECLARED = dl.container_style("availability_domain", "aws", with_kind_token=False)
_GOOD = "#00A4A6"
_GREY = "#7D8998"


def _nodes(**first):
    return [
        dl.Node("a", "a", 200, 200, render=_ICON, **first),
        dl.Node("b", "b", 500, 200, render=_ICON),
    ]


def _build(nodes=None, boundaries=(), legend_lines=None, **kw):
    edges = [dl.Edge("e1", "a", "b", "1", exit=(1.0, 0.5), entry=(0.0, 0.5))]
    return dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=list(boundaries),
        nodes=nodes or _nodes(),
        edges=edges,
        flow_lines=["Flow", "1. step"],
        legend_x=900,
        legend_lines=legend_lines,
        page_w=1400,
        page_h=1100,
        **kw,
    )


def _findings(tmp_path, text):
    p = tmp_path / "t.drawio"
    p.write_text(text, encoding="utf-8")
    return {f["rule"]: f for f in lint(parse_artifacts(str(p))[0])["findings"]}


def _cell_style(text: str, cell_id: str) -> str:
    m = re.search(rf'<mxCell id="{re.escape(cell_id)}"[^>]* style="([^"]*)"', text)
    assert m, cell_id
    return m.group(1)


# --- vocabulary -------------------------------------------------------------


def test_default_build_has_no_emphasis_token():
    text = _build()
    assert "emphasis" not in text and "opacity" not in text
    assert _build(emphasis_labels=None) == text


def test_muted_node_gets_opacity_and_keeps_its_fill():
    style = _cell_style(_build(_nodes(emphasis="muted")), "a")
    assert "emphasis=muted;opacity=35" in style
    assert "fillColor=#ED7100" in style


def test_highlight_node_gets_a_solid_heavy_neutral_ring():
    text = _build(_nodes(emphasis="highlight"))
    ring = _cell_style(text, "overlayring-a")
    assert "strokeWidth=3" in ring and "dashed=0" in ring and "strokeColor=#545B64" in ring
    assert "opacity" not in _cell_style(text, "a")


def test_unmarked_node_gets_no_ring():
    assert "overlayring-b" not in _build(_nodes(emphasis="highlight"))


def test_dimmed_standby_is_muted_with_the_neutral_ring():
    text = _build(_nodes(overlay="standby", emphasis="muted"))
    ring = _cell_style(text, "overlayring-a")
    assert "#D64550" not in ring and "strokeColor=#545B64" in ring
    style = _cell_style(text, "a")
    assert "overlay=standby" in style and "opacity=35" in style


def test_unknown_emphasis_raises():
    with pytest.raises(ValueError, match="unknown emphasis"):
        _build(_nodes(emphasis="bold"))


def test_label_is_validated_and_written():
    text = _build(_nodes(emphasis="muted"), emphasis_labels={"muted": "Not running until recovery"})
    assert "emphasis=muted;opacity=35;emphasislabel=Not running until recovery" in text
    with pytest.raises(ValueError, match="overlay label"):
        _build(_nodes(emphasis="muted"), emphasis_labels={"muted": "a;b"})


def test_legend_lines():
    assert dl.emphasis_legend_lines(_nodes()) == ()
    (line,) = dl.emphasis_legend_lines(_nodes(emphasis="muted"))
    assert line == dl.EMPHASIS_LEGEND_LINES["muted"]
    (lab,) = dl.emphasis_legend_lines(_nodes(emphasis="muted"), emphasis_labels={"muted": "Dimmed"})
    assert lab.startswith("Dimmed = ")


# --- emphasis-legend-coverage -----------------------------------------------


def test_uncovered_emphasis_warns(tmp_path):
    hit = _findings(tmp_path, _build(_nodes(emphasis="muted")))["emphasis-legend-coverage"]
    assert hit["severity"] == "WARNING"
    assert hit["reason"] == "undocumented-emphasis:muted"


def test_token_in_legend_covers(tmp_path):
    legend = ("Legend", *dl.emphasis_legend_lines(_nodes(emphasis="muted")))
    found = _findings(tmp_path, _build(_nodes(emphasis="muted"), legend_lines=legend))
    assert "emphasis-legend-coverage" not in found


def test_display_label_in_legend_covers(tmp_path):
    labels = {"muted": "Not running until recovery"}
    nodes = _nodes(emphasis="muted")
    legend = ("Legend", *dl.emphasis_legend_lines(nodes, emphasis_labels=labels))
    assert legend[1].startswith("Not running until recovery = ")
    found = _findings(tmp_path, _build(nodes, legend_lines=legend, emphasis_labels=labels))
    assert "emphasis-legend-coverage" not in found


def test_label_prose_substring_does_not_cover(tmp_path):
    labels = {"muted": "Not running"}
    legend = ("Legend", "Dashed = nothing is Not running here at all")
    found = _findings(
        tmp_path, _build(_nodes(emphasis="muted"), legend_lines=legend, emphasis_labels=labels)
    )
    assert "emphasis-legend-coverage" in found


def test_no_emphasis_no_finding(tmp_path):
    assert "emphasis-legend-coverage" not in _findings(tmp_path, _build())


def test_dimmed_standby_with_both_lines_is_clean(tmp_path):
    nodes = _nodes(overlay="standby", emphasis="muted")
    legend = (
        "Legend",
        *dl.overlay_legend_lines(nodes),
        *dl.emphasis_legend_lines(nodes),
    )
    found = _findings(tmp_path, _build(nodes, legend_lines=legend))
    assert not {"emphasis-legend-coverage", "overlay-legend-coverage", "overlay-rendered"} & set(
        found
    )


# --- container-style ---------------------------------------------------------


def _box(stroke=_GREY, **kw):
    style = _DECLARED.replace(_GOOD, stroke)
    return dl.Boundary("boundary-x", "box", 100, 100, 700, 300, style=style, **kw)


def test_precondition_recoloured_box_is_flagged(tmp_path):
    assert "container-style" in _findings(tmp_path, _build(boundaries=[_box()]))


def test_correct_colours_stay_clean_when_emphasised(tmp_path):
    for emphasis in ("muted", "highlight"):
        text = _build(boundaries=[_box(stroke=_GOOD, emphasis=emphasis)])
        assert "container-style" not in _findings(tmp_path, text), emphasis


def test_emphasis_is_not_an_escape_hatch_for_a_wrong_colour(tmp_path):
    for emphasis in ("muted", "highlight"):
        text = _build(boundaries=[_box(emphasis=emphasis)])
        assert "container-style" in _findings(tmp_path, text), emphasis


def test_container_emphasis_tokens():
    muted = _cell_style(_build(boundaries=[_box(emphasis="muted")]), "boundary-x")
    assert muted.endswith(";emphasis=muted;opacity=35")
    hi = _cell_style(_build(boundaries=[_box(emphasis="highlight")]), "boundary-x")
    assert hi.endswith(";emphasis=highlight;strokeWidth=3")


# --- neutral lane / panel -----------------------------------------------------


@pytest.mark.parametrize("kind", NEUTRAL_CONTAINER_KINDS)
def test_neutral_lane_is_not_judged_as_a_provider_container(tmp_path, kind):
    assert "container-style" in _findings(tmp_path, _build(boundaries=[_box()]))
    text = _build(boundaries=[_box(container_kind=kind)])
    assert f"kind={kind}" in _cell_style(text, "boundary-x")
    assert "container-style" not in _findings(tmp_path, text)


def test_neutral_lane_is_a_container_under_any_id():
    assert is_boundary_container_style("lane-1", "rounded=0;dashed=1;fillColor=none;kind=lane")
    assert is_boundary_container_style("p", "rounded=1;kind=panel")
    assert not is_boundary_container_style("p", "rounded=1;kind=nonsense")


# --- properties -----------------------------------------------------------------


@given(st.sampled_from(dl.EMPHASIS_TERMS), st.booleans())
def test_emphasis_never_recolours_a_node(term, with_overlay):
    nodes = _nodes(emphasis=term, overlay="standby" if with_overlay else None)
    style = _cell_style(_build(nodes), "a")
    assert "fillColor=#ED7100" in style
    assert style.count("emphasis=") == 1
