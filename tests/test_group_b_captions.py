"""1.19.0 feedback group B: container captions that are not top-aligned.

FB-18/FB-28: ``edge-crosses-container-label`` judged every caption as a band
under the container's top edge, so a ``verticalAlign=bottom`` caption flagged an
edge running along the top (false positive) and missed one running along the
bottom (false negative); a rotated caption (``horizontal=0``) was a top band too.
"""

from __future__ import annotations

from rule_engine import geometry as geo
from rule_engine.geometry import Box, DiagramGeometry, EdgeGeom

TOP = "align=left;verticalAlign=top;spacingLeft=10"
BOTTOM = "align=left;verticalAlign=bottom;spacingLeft=10"
ROTATED = "horizontal=0;align=center;verticalAlign=top"


def _geo(style: str, points: list[tuple[float, float]]) -> DiagramGeometry:
    g = DiagramGeometry()
    g.nodes["s"] = Box("s", 40, 60, 78, 78)
    g.nodes["t"] = Box("t", 700, 60, 78, 78)
    g.containers["c"] = Box("c", 300, 40, 300, 300)
    g.container_labels["c"] = "vpc-primary"
    g.container_styles["c"] = style
    g.edges.append(
        EdgeGeom(
            id="e1",
            source="s",
            target="t",
            orthogonal=True,
            exit=(1.0, 0.5),
            entry=(0.0, 0.5),
            points=points,
        )
    )
    return g


# Runs along the container top edge, through where a top caption sits.
ALONG_TOP = [(200, 60), (650, 60)]
# Runs along the container bottom edge, through where a bottom caption sits.
ALONG_BOTTOM = [(200, 139), (200, 330), (650, 330), (650, 139)]


def _hits(style: str, points: list[tuple[float, float]]) -> list[tuple[str, str]]:
    return geo.check_edge_crosses_container_label(_geo(style, points))


def test_top_caption_unchanged():
    assert _hits(TOP, ALONG_TOP) == [("e1", "c")]
    assert _hits(TOP, ALONG_BOTTOM) == []


def test_bottom_caption_no_false_positive_on_top_run():
    assert _hits(BOTTOM, ALONG_TOP) == []


def test_bottom_caption_flags_run_along_bottom():
    assert _hits(BOTTOM, ALONG_BOTTOM) == [("e1", "c")]


def test_bottom_caption_text_cut_by_vertical_leg():
    pts = [(330, 139), (330, 320), (640, 320)]
    assert _hits(BOTTOM, pts) == [("e1", "c")]
    assert _hits(TOP, pts) == []


def test_rotated_caption_is_a_left_strip():
    assert _hits(ROTATED, ALONG_TOP) == []
    along_left = [(310, 139), (310, 300), (650, 300)]
    assert _hits(ROTATED, along_left) == [("e1", "c")]
    assert _hits(TOP, along_left) == []


def test_caption_box_follows_style():
    box, _ = geo.container_caption_geom("vpc-primary", BOTTOM, Box("c", 300, 40, 300, 300))
    assert box.bottom == 340
    box, _ = geo.container_caption_geom("vpc-primary", TOP, Box("c", 300, 40, 300, 300))
    assert box.y == 40
