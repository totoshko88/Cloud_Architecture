"""``diagram_class: slide`` (1.20.0): opt-in class, scoped rules, builder options."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import diagram_layout as dl
from rule_engine.cli import parse_artifacts
from rule_engine.linter import lint
from rule_engine.raster_gate import RasterRef
from rule_engine.slide import (
    DEFAULT_ASPECT,
    DEFAULT_MAX_MODEL_WIDTH,
    SlideSpec,
    font_px_for,
    parse_slide_block,
    pt_for,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "slide"
SLIDE_RULES = ("slide-config", "slide-width", "slide-aspect", "slide-min-pt", "slide-caption-wrap")

_ICON = dl.builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;"
    "fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"
)
_TITLE = "aws t — 123456789012 / us-east-1 | 2026-10-19 | v1"


def _findings(name: str) -> dict[str, dict]:
    art = parse_artifacts(str(FIXTURES / f"{name}.drawio"))[0]
    return {f["rule"]: f for f in lint(art)["findings"]}


def _build(**kw):
    nodes = [dl.Node("a", "a", 100, 100, render=_ICON), dl.Node("b", "b", 400, 100, render=_ICON)]
    edges = [dl.Edge("e1", "a", "b", "1", exit=(1.0, 0.5), entry=(0.0, 0.5))]
    return dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. a to b"],
        legend_x=700,
        page_w=1100,
        page_h=500,
        **kw,
    )


# ------------------------------------------------------------------ fixtures


def test_passing_slide_has_no_slide_finding():
    found = _findings("pass")
    assert [r for r in SLIDE_RULES if r in found] == []
    assert "title-versioned" not in found


@pytest.mark.parametrize(
    ("name", "rule"),
    [
        ("fail-width", "slide-width"),
        ("fail-aspect", "slide-aspect"),
        ("fail-min-pt", "slide-min-pt"),
        ("fail-config", "slide-config"),
        ("fail-caption-wrap", "slide-caption-wrap"),
    ],
)
def test_each_failing_fixture_trips_only_its_rule_as_warning(name, rule):
    found = _findings(name)
    assert [r for r in SLIDE_RULES if r in found] == [rule]
    assert found[rule]["severity"] == "WARNING"


def test_same_drawio_as_flow_is_untouched_by_slide_rules():
    found = _findings("not-slide")
    assert [r for r in SLIDE_RULES if r in found] == []
    assert "unknown-diagram-class" not in found


def test_slide_is_a_known_class():
    assert "unknown-diagram-class" not in _findings("pass")


def test_min_pt_reason_names_the_worst_pt():
    reason = _findings("fail-min-pt")["slide-min-pt"]["reason"]
    # 12 px * 8.75 in * 72 / 1020 px = 7.4 pt
    assert reason == "slide-min-pt:7.4"


# ------------------------------------------------------------------ config


def test_no_block_gives_defaults_and_no_errors():
    spec, errors = parse_slide_block({"diagram_class": "slide"})
    assert spec == SlideSpec()
    assert errors == ()
    assert spec.aspect == DEFAULT_ASPECT
    assert spec.max_model_width == DEFAULT_MAX_MODEL_WIDTH


def test_other_classes_have_no_slide_spec():
    assert parse_slide_block({"diagram_class": "flow", "slide": {"min_pt": 3}}) == (None, ())
    assert parse_slide_block(None) == (None, ())


def test_block_validation_reasons():
    _, errors = parse_slide_block(
        {
            "diagram_class": "slide",
            "slide": {"min_pt": -1, "aspect": [3, 2], "title": "hidden", "x": 1},
        }
    )
    assert errors == (
        "unknown-key:x",
        "figure_width_in-missing",
        "min_pt-not-positive-number",
        "title-not-metadata-or-visible",
        "aspect-not-ascending-pair",
    )


def test_furniture_default_is_two_points_below_min_pt():
    spec, _ = parse_slide_block(
        {"diagram_class": "slide", "slide": {"figure_width_in": 8, "min_pt": 10}}
    )
    assert spec is not None
    assert spec.furniture_min_pt == 8.0


@given(
    px=st.floats(min_value=1, max_value=200),
    width=st.floats(min_value=100, max_value=5000),
    inches=st.floats(min_value=1, max_value=20),
)
def test_font_px_for_inverts_pt_for(px, width, inches):
    assert font_px_for(pt_for(px, width, inches), width, inches) == pytest.approx(px)


# ------------------------------------------------------------------ builder


def test_defaults_are_byte_identical():
    assert _build() == _build(title_mode="visible", approach_step=None)


def test_title_metadata_hides_the_cell_but_keeps_its_text():
    text = _build(title_mode="metadata")
    assert re.search(r'<mxCell id="title"[^>]* visible="0"', text)
    assert _TITLE in text
    assert 'visible="0"' not in _build()


def test_hidden_title_is_not_measured_and_its_format_is_still_checked(tmp_path):
    def lint_text(title: str, mode: str):
        nodes = [dl.Node("a", "a", 100, 100, render=_ICON)]
        text = dl.build_diagram(
            diagram_id="t",
            diagram_name="t",
            title=title,
            boundaries=[],
            nodes=nodes,
            edges=[],
            flow_lines=["Flow"],
            legend_x=700,
            page_w=1100,
            page_h=500,
            title_mode=mode,
        )
        p = tmp_path / f"{mode}.drawio"
        p.write_text(text, encoding="utf-8")
        art = parse_artifacts(str(p))[0]
        return art, {f["rule"] for f in lint(art)["findings"]}

    hidden, _ = lint_text(_TITLE, "metadata")
    shown, _ = lint_text(_TITLE, "visible")
    assert "title" not in hidden.geometry.text_boxes
    assert "title" in shown.geometry.text_boxes
    assert hidden.title_cell == _TITLE
    _, rules = lint_text("untitled", "metadata")
    assert "title-versioned" in rules


def test_flow_and_legend_can_be_pinned_independently():
    text = _build(flow_xy=(40, 400), legend_xy=(300, 420))
    flow = re.search(r'id="flow-legend".*?<mxGeometry x="(\d+)" y="(\d+)"', text, re.S)
    legend = re.search(r'id="legend".*?<mxGeometry x="(\d+)" y="(\d+)"', text, re.S)
    assert flow is not None
    assert legend is not None
    assert flow.groups() == ("40", "400")
    assert legend.groups() == ("300", "420")


def test_row_below_mode_honours_the_pins():
    text = _build(legend_mode="row-below", flow_xy=(40, 400), legend_xy=(500, 410))
    legend = re.search(r'id="legend".*?<mxGeometry x="(\d+)" y="(\d+)"', text, re.S)
    assert legend is not None
    assert legend.groups() == ("500", "410")


def test_bad_builder_options_raise():
    with pytest.raises(ValueError, match="title_mode"):
        _build(title_mode="hidden")
    with pytest.raises(ValueError, match="approach_step"):
        _build(approach_step=5)


def test_approach_step_shortens_the_contact_stub():
    def first_leg(step):
        nodes = [dl.Node("a", "a", 100, 100, render=_ICON), dl.Node("b", "b", 220, 200, render=_ICON)]
        edges = [dl.Edge("e1", "a", "b", "1", exit=(1.0, 0.5), entry=(0.0, 0.5))]
        text = dl.build_diagram(
            diagram_id="t",
            diagram_name="t",
            title=_TITLE,
            boundaries=[],
            nodes=nodes,
            edges=edges,
            flow_lines=["Flow", "1. x"],
            legend_x=700,
            page_w=1100,
            page_h=500,
            caption_safe=False,
            approach_step=step,
        )
        return text

    assert first_leg(None) == first_leg(30)
    assert first_leg(10) != first_leg(30)


# ------------------------------------------------------------------ lint scope


def test_legend_placement_ignores_the_right_margin_for_slides(tmp_path):
    nodes = [dl.Node("a", "a", 400, 100, render=_ICON), dl.Node("b", "b", 600, 100, render=_ICON)]
    text = dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[dl.Boundary("acct", "acct", 340, 60, 420, 220)],
        nodes=nodes,
        edges=[dl.Edge("e1", "a", "b", "1", exit=(1.0, 0.5), entry=(0.0, 0.5))],
        flow_lines=["Flow", "1. a to b"],
        legend_x=900,
        page_w=1100,
        page_h=500,
        flow_xy=(20, 100),
        legend_xy=(20, 200),
    )
    for cls, expect in (("slide", False), ("flow", True)):
        d = tmp_path / cls
        d.mkdir()
        (d / "t.drawio").write_text(text, encoding="utf-8")
        (d / "t.diagram.md").write_text(f"---\ndiagram_class: {cls}\n---\n# t\n", encoding="utf-8")
        art = parse_artifacts(str(d / "t.drawio"))[0]
        reasons = [
            f.get("reason", "") for f in lint(art)["findings"] if f["rule"] == "legend-placement"
        ]
        assert any("left-of-diagram-body" in r for r in reasons) is expect


def test_slide_raster_budget_is_the_flow_budget():
    chk = RasterRef("a.drawio", "a.drawio.png", True, 1600, 400_000, diagram_class="slide")
    assert (chk.max_width, chk.max_size, chk.max_height) == (1600, 500 * 1024, 1000)
    assert chk.width_ok
