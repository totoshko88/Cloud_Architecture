"""1.24.0: a band-group box stays inside its holding boundary.

Since 1.21.0 the box grew to enclose member captions and the group caption,
which pushed it past the region box (lint ``container-overlap`` and
``container-padding`` ERRORs on a WF2-style spec).
"""

from __future__ import annotations

import re

from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.diagram_layout import ICON_SIZE, Boundary, Node, band_group_cells

_GEOM = re.compile(
    r'id="bandgroup-(\d+)".*?<mxGeometry x="(-?\d+)" y="(-?\d+)" width="(\d+)"', re.S
)
_STYLE = "rounded=0;fillColor=none;"


def _boxes(xml: str) -> list[tuple[int, int]]:
    return [(int(x), int(x) + int(w)) for _i, x, _y, w in _GEOM.findall(xml)]


def _region() -> Boundary:
    return Boundary(
        id="region", label="Region", x=70, y=0, w=800, h=900, style=_STYLE, kind="region"
    )


def _nodes(n: int, label: str) -> list[Node]:
    return [Node(id=f"n{i}", label=label, x=100 + i * 160, y=100) for i in range(n)]


def test_wide_captions_do_not_push_group_past_region():
    region = _region()
    nodes = _nodes(5, "A very long member caption that is wider than its icon")
    groups = (("A long group caption for the first band group", tuple(n.id for n in nodes)),)
    for x0, x1 in _boxes(band_group_cells(groups, nodes, None, [region])):
        assert x0 >= region.x + 10
        assert x1 <= region.x + region.w - 10


def test_group_inside_region_is_unchanged():
    nodes = _nodes(2, "db")
    groups = (("g", ("n0", "n1")),)
    assert band_group_cells(groups, nodes, None, [_region()]) == band_group_cells(groups, nodes)


@settings(max_examples=60, deadline=None)
@given(
    n=st.integers(1, 5),
    label=st.text("abcdefgh ", min_size=1, max_size=70),
    cap=st.text("abcdefgh ", min_size=1, max_size=90),
)
def test_group_box_contained_by_region(n, label, cap):
    region = _region()
    nodes = _nodes(n, label)
    xml = band_group_cells(((cap, tuple(x.id for x in nodes)),), nodes, None, [region])
    for x0, x1 in _boxes(xml):
        assert region.x + 10 <= x0 and x1 <= region.x + region.w - 10
    assert ICON_SIZE > 0
