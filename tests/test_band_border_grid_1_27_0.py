"""1.27.0: band-group borders sit on the grid and never shrink below their need.

``band_group_cells`` used ``int()`` of caption-widened widths, which left the
left/right/bottom borders 1-9 px off the 10px grid the edge corridors snap to,
so a corridor beside a border read as riding it (``edge-on-container-border``).
No icon assets are needed: the box is pure arithmetic on ``Node`` positions.
"""

from __future__ import annotations

import re

from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.diagram_layout import (
    _BAND_GROUP_CAPTION,
    _BAND_GROUP_PAD,
    ICON_SIZE,
    Boundary,
    Node,
    band_group_cells,
)
from rule_engine.geometry import GRID
from rule_engine.text_metrics import caption_text_width

_GEOM = re.compile(
    r'id="bandgroup-\d+".*?<mxGeometry x="(-?\d+)" y="(-?\d+)" width="(\d+)" height="(\d+)"',
    re.S,
)
_STYLE = "rounded=0;fillColor=none;"


def _boxes(xml: str) -> list[tuple[int, int, int, int]]:
    """(x0, y0, x1, y1) of every group box."""
    return [(int(x), int(y), int(x) + int(w), int(y) + int(h)) for x, y, w, h in _GEOM.findall(xml)]


def _nodes(n: int, label: str, x: int = 103, y: int = 107) -> list[Node]:
    return [Node(id=f"n{i}", label=label, x=x + i * 157, y=y) for i in range(n)]


def test_borders_on_grid_for_off_grid_members_and_wide_caption() -> None:
    nodes = _nodes(3, "svc")
    groups = (("A caption wide enough to widen the box past its members", ("n0", "n1", "n2")),)
    ((x0, y0, x1, y1),) = _boxes(band_group_cells(groups, nodes))
    assert all(v % GRID == 0 for v in (x0, y0, x1, y1))


def test_never_shrinks_below_member_or_caption_need() -> None:
    nodes = _nodes(2, "svc")
    cap = "A caption wide enough to widen the box past its members"
    ((x0, y0, x1, y1),) = _boxes(band_group_cells(((cap, ("n0", "n1")),), nodes))
    assert x0 <= nodes[0].x - _BAND_GROUP_PAD
    assert y0 <= nodes[0].y - _BAND_GROUP_PAD - _BAND_GROUP_CAPTION
    assert x1 >= nodes[1].x + ICON_SIZE + _BAND_GROUP_PAD
    assert y1 >= nodes[0].y + ICON_SIZE + _BAND_GROUP_PAD
    assert x1 - x0 >= caption_text_width(cap, font_px=12) + 2 * _BAND_GROUP_PAD


def test_grid_aligned_members_only_move_outward() -> None:
    nodes = _nodes(2, "db", x=100, y=100)
    ((x0, y0, _x1, _y1),) = _boxes(band_group_cells((("g", ("n0", "n1")),), nodes))
    assert x0 == 80  # 100 - pad, already on the grid
    assert y0 == 50  # 100 - pad - caption = 52, floored (outward)


def test_holder_clamp_stays_inside_one_grid_step() -> None:
    region = Boundary(id="region", label="R", x=73, y=0, w=807, h=900, style=_STYLE, kind="region")
    nodes = _nodes(5, "A very long member caption that is wider than its icon", x=100)
    groups = (("A long group caption for the first band group", tuple(n.id for n in nodes)),)
    ((x0, y0, x1, y1),) = _boxes(band_group_cells(groups, nodes, None, [region]))
    assert y0 % GRID == 0  # x borders follow the holder (73 + 10), off the grid
    assert x0 >= region.x + GRID
    assert x1 <= region.x + region.w - GRID
    assert y1 <= region.y + region.h - GRID


@settings(max_examples=60, deadline=None)
@given(
    n=st.integers(1, 5),
    x=st.integers(0, 400),
    y=st.integers(60, 400),
    label=st.text("abcdefgh ", min_size=1, max_size=40),
    cap=st.text("abcdefgh ", min_size=1, max_size=90),
)
def test_property_on_grid_and_encloses_members(n: int, x: int, y: int, label: str, cap: str):
    nodes = _nodes(n, label, x=x, y=y)
    xml = band_group_cells(((cap, tuple(k.id for k in nodes)),), nodes)
    ((x0, y0, x1, y1),) = _boxes(xml)
    assert all(v % GRID == 0 for v in (x0, y0, x1, y1))
    assert x0 <= min(k.x for k in nodes) - _BAND_GROUP_PAD
    assert x1 >= max(k.x for k in nodes) + ICON_SIZE + _BAND_GROUP_PAD
    assert y0 <= y - _BAND_GROUP_PAD - _BAND_GROUP_CAPTION
    assert y1 >= y + ICON_SIZE + _BAND_GROUP_PAD
