"""A route lane above every box is lifted out of the title band (FB-FDE-3, step 1)."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.geometry import Box
from rule_engine.layout.base import TITLE_BAND
from rule_engine.layout.model import DiagramSpec, EdgeSpec, PlacedDiagram, PlacedEdge
from rule_engine.layout.pipeline import _normalise_origin

PAD = 30
GRID = 10


def _placed(lane_y: int) -> PlacedDiagram:
    spec = DiagramSpec("t", "t", "north-south", (), (), (), ("Flow",), "t")
    nodes = {"a": Box("a", 100, 200, 78, 78), "b": Box("b", 400, 200, 78, 78)}
    edge = PlacedEdge(
        EdgeSpec("e1", "b", "a", "1"),
        (1.0, 0.5),
        (0.5, 0.0),
        [(480, lane_y), (140, lane_y)],
    )
    return PlacedDiagram(spec, nodes, {}, [edge], 600, 200)


def _top_lane(placed: PlacedDiagram) -> int:
    return min(py for pe in placed.edges for _px, py in pe.points)


def test_lane_in_the_title_band_is_lifted_below_it() -> None:
    out = _normalise_origin(_placed(0), (PAD, PAD + TITLE_BAND))
    assert _top_lane(out) >= PAD + TITLE_BAND + GRID
    assert min(b.y for b in out.nodes.values()) > _top_lane(out)


def test_without_a_title_margin_nothing_changes() -> None:
    assert _top_lane(_normalise_origin(_placed(0))) == 0


def test_a_lane_below_the_top_box_is_left_alone() -> None:
    placed = _placed(260)  # the lane runs under the boxes, not above them
    out = _normalise_origin(placed, (PAD, PAD + TITLE_BAND))
    assert out.nodes["a"].y == PAD + TITLE_BAND


@given(st.integers(min_value=-300, max_value=190))
def test_a_lane_above_the_boxes_always_clears_the_title_band(lane: int) -> None:
    lane = lane // GRID * GRID
    out = _normalise_origin(_placed(lane), (PAD, PAD + TITLE_BAND))
    assert _top_lane(out) >= PAD + TITLE_BAND + GRID
