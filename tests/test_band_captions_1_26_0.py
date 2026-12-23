"""1.26.0 (PR-D): band-mode edges leave group captions; text labels leave captions.

Hand-written ``.drawio`` documents (no icon assets): two ``bandgroup-*`` boxes
stacked north-south with a left-aligned caption each. A vertical leg that runs
through the lower group's caption text is moved to an x right of the text
(1b-B), and a text edge label printed on a caption slides along its edge
(1b-D).
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.band_caption_repair import (
    caption_cuts,
    is_band_mode,
    plan_band_caption_repair_geo,
)
from rule_engine.caption_routing import _score
from rule_engine.drawio_model import parse_drawio
from rule_engine.geometry import (
    GRID,
    build_geometry,
    check_edge_crosses_container_label,
    check_text_label_on_container_caption,
    edge_polyline,
    resolve_marker_collisions,
)
from rule_engine.linter import _check_marker_on_container_caption

_GROUP = (
    "rounded=1;whiteSpace=wrap;html=1;dashed=0;strokeColor=#9AA5B1;fillColor=none;"
    "verticalAlign=top;align=left;fontColor=#5A6B7B;fontSize=12;spacingLeft=6;spacingTop=4"
)
_ICON = (
    "shape=mxgraph.flowchart.process;html=1;verticalLabelPosition=bottom;"
    "verticalAlign=top;align=center;fontSize=12;aspect=fixed"
)
_EDGE = "edgeStyle=orthogonalEdgeStyle;html=1;endArrow=open;endFill=0;exitPerimeter=0;"


def _node(nid: str, x: int, y: int) -> str:
    return (
        f'<mxCell id="{nid}" value="{nid}" style="{_ICON}" vertex="1" parent="1">'
        f'<mxGeometry x="{x}" y="{y}" width="78" height="78" as="geometry"/></mxCell>'
    )


def _group(gid: str, caption: str, x: int, y: int, w: int, h: int) -> str:
    return (
        f'<mxCell id="{gid}" value="{caption}" style="{_GROUP}" vertex="1" parent="1">'
        f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>'
    )


def _edge(eid, src, tgt, exit_, entry, pts, label="1", label_x=None) -> str:
    style = (
        f"{_EDGE}exitX={exit_[0]};exitY={exit_[1]};entryX={entry[0]};entryY={entry[1]};"
    )
    points = "".join(f'<mxPoint x="{x}" y="{y}"/>' for x, y in pts)
    xattr = f' x="{label_x}"' if label_x is not None else ""
    return (
        f'<mxCell id="{eid}" value="{label}" style="{style}" edge="1" parent="1" '
        f'source="{src}" target="{tgt}"><mxGeometry relative="1"{xattr} as="geometry">'
        f'<Array as="points">{points}</Array></mxGeometry></mxCell>'
    )


def _doc(cells: list[str]) -> bytes:
    body = "".join(cells)
    return (
        '<mxfile><diagram id="p" name="p"><mxGraphModel gridSize="10"><root>'
        '<mxCell id="0"/><mxCell id="1" parent="0"/>'
        f"{body}</root></mxGraphModel></diagram></mxfile>"
    ).encode()


def _band_doc(caption_chars: int = 40, leg_x: int = 220) -> bytes:
    """``a`` in group 0, ``c`` at the right of group 1; edge ``e1`` drops at
    ``leg_x`` through group 1's caption, then runs right to ``c``'s left face."""
    caption = ("Lower band caption " * 6)[:caption_chars]
    return _doc(
        [
            _group("bandgroup-0", "Upper band", 60, 100, 700, 170),
            _group("bandgroup-1", caption, 60, 330, 700, 170),
            _node("a", 120, 160),
            _node("c", 600, 400),
            _edge("e1", "a", "c", (1, 0.5), (0, 0.5), [(leg_x, 199), (leg_x, 439)]),
        ]
    )


def _geo(xml: bytes):
    return build_geometry(parse_drawio(xml, path="band.drawio")[0])


def test_vertical_leg_leaves_the_caption_text() -> None:
    geo = _geo(_band_doc())
    assert is_band_mode(geo)
    before = check_edge_crosses_container_label(geo)
    assert ("e1", "group:bandgroup-1") in before
    plan, after = plan_band_caption_repair_geo(geo)
    assert set(plan.routes) == {"e1"}
    assert check_edge_crosses_container_label(after) == []
    poly = edge_polyline(after, after.edges[0])
    assert all(p[0] == q[0] or p[1] == q[1] for p, q in zip(poly, poly[1:]))
    sb, sa = _score(geo), _score(after)
    assert (sa.errors, sa.crossings) <= (sb.errors, sb.crossings)


def test_plan_is_deterministic() -> None:
    xml = _band_doc()
    a, _ = plan_band_caption_repair_geo(_geo(xml))
    b, _ = plan_band_caption_repair_geo(_geo(xml))
    assert a.routes == b.routes


def test_no_band_group_means_no_change() -> None:
    xml = _band_doc().replace(b"bandgroup-", b"flowgroup-")
    geo = _geo(xml)
    assert not is_band_mode(geo)
    plan, after = plan_band_caption_repair_geo(geo)
    assert plan.routes == {}
    assert after.edges == geo.edges


def test_frozen_edge_is_kept() -> None:
    plan, _ = plan_band_caption_repair_geo(_geo(_band_doc()), frozen={"e1"})
    assert plan.routes == {}


@settings(max_examples=25, deadline=None)
@given(caption_chars=st.integers(10, 60), leg_step=st.integers(0, 6))
def test_routes_clear_the_caption_when_a_free_x_exists(caption_chars, leg_step) -> None:
    """Group 1 is 700 wide and its caption at most 60 chars (430px), so a free
    x right of the text always exists between it and ``c``: the planned route
    never cuts a caption and never adds an error or a crossing."""
    leg_x = 210 + leg_step * GRID
    geo = _geo(_band_doc(caption_chars, leg_x))
    _plan, after = plan_band_caption_repair_geo(geo)
    assert caption_cuts(after, after.edges[0]) == []
    sb, sa = _score(geo), _score(after)
    assert sa.errors <= sb.errors and sa.crossings <= sb.crossings


# --- 1b-D: text labels -------------------------------------------------------


def _label_doc(label_x=None) -> bytes:
    """A ``read-only`` label whose midpoint sits in group 1's caption strip."""
    return _doc(
        [
            _group("bandgroup-0", "Upper band", 60, 100, 700, 170),
            _group("bandgroup-1", "Lower band with a long caption here", 60, 330, 700, 170),
            _node("a", 120, 160),
            _node("b", 600, 400),
            _edge(
                "e1",
                "a",
                "b",
                (1, 0.5),
                (0.5, 0),
                [(230, 199), (230, 345), (639, 345)],
                label="read-only",
                label_x=label_x,
            ),
        ]
    )


def test_text_label_on_caption_is_reported_and_slides_off() -> None:
    geo = _geo(_label_doc(label_x=-0.25))
    hits = check_text_label_on_container_caption(geo)
    assert hits == [("e1", "group:bandgroup-1")]
    moved = resolve_marker_collisions(geo)
    assert set(moved) == {"e1"}
    from dataclasses import replace

    slid = replace(geo, edges=[replace(e, label_pos=moved[e.id]) for e in geo.edges])
    assert check_text_label_on_container_caption(slid) == []
    # Idempotent: a second pass moves nothing.
    assert resolve_marker_collisions(slid) == {}


def test_text_label_rule_is_a_warning() -> None:
    from rule_engine.linter import Artifact

    art = Artifact(kind="diagram", path="band.drawio")
    art.geometry = _geo(_label_doc(label_x=-0.25))
    hit = _check_marker_on_container_caption(art)
    assert hit
    assert hit.reason == "text-label-on-container-caption"
    assert hit.severity is None
