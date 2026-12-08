"""Opt-in container growth report and bound (FB-14, 1.19.0).

Default output is byte-identical; ``growth_report`` only observes;
``max_container_growth=0`` keeps the planner from widening a container.
"""

from __future__ import annotations

from rule_engine import diagram_layout as dl
from rule_engine import geometry as geo
from rule_engine.drawio_model import parse_drawio

_ICON = dl.builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;"
    "fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"
)
_TITLE = "aws t — 123456789012 / us-east-1 | 2026-10-19 | v1"


def _build(boundaries, **kw):
    nodes = [
        dl.Node("a", "a-wide-service-name", 200, 200, render=_ICON),
        dl.Node("b", "b", 200, 400, render=_ICON),
    ]
    edges = [dl.Edge("e1", "a", "b", "1", exit=(0.5, 1.0), entry=(0.5, 0.0))]
    return dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=boundaries,
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. step"],
        legend_x=338,
        page_w=1400,
        page_h=1100,
        **kw,
    )


def _box(text: str):
    g = geo.build_geometry(parse_drawio(text.encode(), path="t")[0])
    return g.containers["boundary-acct"]


def _acct(w: int = 138):
    return [dl.Boundary("boundary-acct", "acct", 170, 140, w, 400)]


def test_default_output_is_unchanged_by_the_new_parameters():
    base = _build(_acct())
    report: list[str] = []
    assert _build(_acct(), growth_report=report) == base
    assert _build(_acct(), max_container_growth=None) == base


def test_growth_is_reported_with_the_edge_that_needed_it():
    report: list[str] = []
    text = _build(_acct(), growth_report=report)
    grown = int(_box(text).w - 138)
    assert grown > 0
    assert report == [f"container-grown:boundary-acct:+{grown}x+0:edge=e1"]


def test_no_growth_reports_nothing():
    report: list[str] = []
    _build(_acct(w=400), growth_report=report)
    assert report == []


def test_zero_bound_is_a_fixed_grid():
    report: list[str] = []
    text = _build(_acct(), growth_report=report, max_container_growth=0)
    assert _box(text).w == 138
    assert report == []


def test_explicit_plan_over_the_bound_is_flagged():
    report: list[str] = []
    plan = dl._plan_from_text(_build(_acct(), caption_safe=False))
    _build(_acct(), caption_plan=plan, growth_report=report, max_container_growth=1)
    assert report[-1] == "growth-over-limit:boundary-acct"
