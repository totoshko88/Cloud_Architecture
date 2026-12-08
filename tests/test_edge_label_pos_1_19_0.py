"""``Edge.label_pos`` (FB-24, 1.19.0): the builder can place a marker.

``None`` (default) writes no ``x`` and the output is byte-identical; a value in
``0..1`` becomes the signed ``mxGeometry x`` draw.io reads; a pinned marker the
de-collision pass still has to move is reported through ``marker_report``.
"""

from __future__ import annotations

import re

import pytest

from rule_engine import diagram_layout as dl
from rule_engine import geometry as geo
from rule_engine.drawio_model import parse_drawio

_ICON = dl.builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;"
    "fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"
)
_TITLE = "aws t — 123456789012 / us-east-1 | 2026-10-19 | v1"


def _build(edges, **kw):
    nodes = [
        dl.Node("a", "a", 200, 200, render=_ICON),
        dl.Node("b", "b", 200, 500, render=_ICON),
    ]
    return dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. one", "2. two"],
        legend_x=500,
        page_w=1400,
        page_h=1100,
        **kw,
    )


def _edge(eid="e1", marker="1", exit_x=0.5, **kw):
    return dl.Edge(eid, "a", "b", marker, exit=(exit_x, 1.0), entry=(exit_x, 0.0), **kw)


def _label_x(text: str, eid: str) -> float | None:
    g = geo.build_geometry(parse_drawio(text.encode(), path="t")[0])
    return next(e.label_pos for e in g.edges if e.id == eid)


def test_default_writes_no_label_x():
    text = _build([_edge()])
    assert _build([_edge(label_pos=None)]) == text
    assert re.search(r'<mxCell id="e1".*?<mxGeometry relative="1"', text, re.S)


@pytest.mark.parametrize("pos,signed", [(0.1, -0.8), (0.25, -0.5), (0.5, 0.0001), (0.7, 0.4)])
def test_label_pos_is_the_signed_geometry_x(pos, signed):
    text = _build([_edge(label_pos=pos)])
    assert _label_x(text, "e1") == pytest.approx(signed)


def test_explicit_position_changes_only_the_label_x():
    plain = _build([_edge()])
    placed = _build([_edge(label_pos=0.25)])
    assert placed == plain.replace(
        '<mxGeometry relative="1"', '<mxGeometry x="-0.5" relative="1"', 1
    )


@pytest.mark.parametrize("bad", [-0.1, 1.5])
def test_label_pos_out_of_range_is_rejected(bad):
    with pytest.raises(ValueError, match="label_pos"):
        _edge(label_pos=bad)


def test_unmoved_pinned_marker_reports_nothing():
    report: list[str] = []
    _build([_edge(label_pos=0.25)], marker_report=report)
    assert report == []


def test_marker_past_the_slide_limit_is_moved_and_reported():
    # label_pos=1.0 puts the number on the target icon; the slide moves it.
    report: list[str] = []
    assert _build([_edge(label_pos=1.0)]) == _build([_edge(label_pos=1.0)], marker_report=[])
    text = _build([_edge(label_pos=1.0)], marker_report=report)
    final = (_label_x(text, "e1") + 1.0) / 2.0
    assert report == [f"marker-moved:e1:1.0000->{final:.4f}"]
