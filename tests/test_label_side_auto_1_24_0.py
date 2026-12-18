"""1.24.0 (A2 part 2): ``label_side="auto"``, opt-in.

``auto`` is resolved in ``build_diagram`` from the contact faces of the incident
edges: the first of bottom, right, top, left whose face carries no contact, whose
caption box no incident edge strikes and (off ``bottom``) that fits, else bottom.
The drawn cell carries the concrete side. Built-in stencil, no icon pack needed.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.cli import parse_artifacts
from rule_engine.diagram_layout import (
    ICON_SIZE,
    Boundary,
    Edge,
    Node,
    build_diagram,
    builtin_icon,
    resolve_auto_label_sides,
)
from rule_engine.drawio_model import parse_drawio
from rule_engine.geometry import Box, build_geometry, segment_crosses_box
from rule_engine.geometry.captions import label_side_of_style, side_caption_box
from rule_engine.layout.base import SpecError
from rule_engine.layout.pipeline import layout
from rule_engine.linter import lint
from rule_engine.relayout_cli import relayout_text
from tests.test_label_side_1_23_0 import _LABELS, _build, _spec

_ICON = builtin_icon("shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;")
_FACE = {"bottom": (0.5, 1.0), "right": (1.0, 0.5), "top": (0.5, 0.0), "left": (0.0, 0.5)}
_HUB = (400, 400)


def _hub(side: str = "auto") -> Node:
    return Node(id="hub", label="hub service", x=_HUB[0], y=_HUB[1], render=_ICON, label_side=side)


def _peer(i: int, x: int, y: int) -> Node:
    return Node(id=f"p{i}", label=f"peer {i}", x=x, y=y, render=_ICON)


#: A far peer for every face of the hub, and the hub contact that reaches it.
_PEERS = {
    "bottom": (400, 800),
    "right": (900, 400),
    "top": (400, 0),
    "left": (0, 400),
}


def _star(faces: tuple[str, ...], hub_side: str = "auto") -> tuple[list[Node], list[Edge]]:
    nodes = [_hub(hub_side)]
    edges = []
    for i, f in enumerate(faces):
        px, py = _PEERS[f]
        nodes.append(_peer(i, px, py))
        edges.append(Edge(id=f"e{i}", source="hub", target=f"p{i}", marker="1", exit=_FACE[f]))
    return nodes, edges


def _resolved(faces: tuple[str, ...]) -> str:
    nodes, edges = _star(faces)
    out = resolve_auto_label_sides(nodes, edges, [])
    return next(n for n in out if n.id == "hub").label_side


def test_no_auto_returns_the_same_nodes() -> None:
    nodes, edges = _star(("bottom",), "bottom")
    assert resolve_auto_label_sides(nodes, edges, []) == nodes


@pytest.mark.parametrize(
    ("faces", "want"),
    [
        ((), "bottom"),
        (("right",), "bottom"),
        (("bottom",), "right"),
        (("bottom", "right"), "top"),
        (("bottom", "right", "top"), "left"),
        (("bottom", "right", "top", "left"), "bottom"),
    ],
)
def test_first_free_face_in_order(faces: tuple[str, ...], want: str) -> None:
    assert _resolved(faces) == want


def test_an_incoming_contact_blocks_its_face() -> None:
    nodes, edges = _star(())
    nodes.append(_peer(9, 400, 800))
    edges.append(Edge(id="in", source="p9", target="hub", marker="1", entry=_FACE["bottom"]))
    out = resolve_auto_label_sides(nodes, edges, [])
    assert next(n for n in out if n.id == "hub").label_side == "right"


def test_a_neighbour_in_the_way_skips_the_side() -> None:
    nodes, edges = _star(("bottom",))
    nodes.append(_peer(7, _HUB[0] + ICON_SIZE + 10, _HUB[1]))  # sits where a right caption goes
    out = resolve_auto_label_sides(nodes, edges, [])
    assert next(n for n in out if n.id == "hub").label_side == "top"


def test_a_container_edge_skips_the_side() -> None:
    nodes, edges = _star(("bottom",))
    box = Boundary(id="b", label="b", x=380, y=300, w=130, h=300)  # right caption would leave it
    out = resolve_auto_label_sides(nodes, edges, [box])
    assert next(n for n in out if n.id == "hub").label_side == "top"


def test_a_routed_edge_through_the_bottom_caption_skips_it() -> None:
    # No contact on the bottom face, but a waypoint run passes through the caption.
    nodes, edges = _star(("right",))
    run = ((500, 439), (500, 490), (430, 490), (430, 600), (940, 600))
    edges[0] = replace(edges[0], points=run)
    assert resolve_auto_label_sides(nodes, edges, [])[0].label_side != "bottom"


def test_explicit_sides_are_untouched() -> None:
    nodes, edges = _star(("bottom",), "left")
    assert resolve_auto_label_sides(nodes, edges, []) == nodes


def test_caption_less_node_stays_bottom() -> None:
    nodes, edges = _star(("bottom",))
    nodes[0] = replace(nodes[0], label="")
    assert resolve_auto_label_sides(nodes, edges, [])[0].label_side == "bottom"


@settings(max_examples=60, deadline=None)
@given(faces=st.lists(st.sampled_from(sorted(_PEERS)), unique=True, max_size=4).map(tuple))
def test_property_auto_never_picks_a_contact_face(faces: tuple[str, ...]) -> None:
    nodes, edges = _star(faces)
    first = resolve_auto_label_sides(nodes, edges, [])
    assert first == resolve_auto_label_sides(nodes, edges, [])  # deterministic
    side = first[0].label_side
    assert side in ("bottom", "right", "top", "left")
    if len(faces) < 4:
        assert side not in faces
    icon = first[0]
    cap = side_caption_box(Box("hub", icon.x, icon.y, ICON_SIZE, ICON_SIZE), icon.label, side)
    if side != "bottom" or len(faces) < 4:
        for e in edges:
            pts = [(icon.x + e.exit[0] * ICON_SIZE, icon.y + e.exit[1] * ICON_SIZE), *e.points]
            at = next(n for n in nodes if n.id == e.target)
            pts.append((at.x + e.entry[0] * ICON_SIZE, at.y + e.entry[1] * ICON_SIZE))
            assert not any(
                segment_crosses_box(p, q, cap) for p, q in zip(pts, pts[1:], strict=False)
            )


def _geo(xml: str):
    return build_geometry(parse_drawio(xml, path="<t>")[0])


def _doc(nodes: list[Node], edges: list[Edge]) -> str:
    return build_diagram(
        diagram_id="a",
        diagram_name="a",
        title="side | 2026-12-18 | v1",
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. step (HTTPS)"],
        legend_x=1000,
        pinned_ids=(),
    )


def test_bytes_equal_explicit_bottom_when_the_bottom_face_is_free() -> None:
    assert _doc(*_star(("right",), "auto")) == _doc(*_star(("right",), "bottom"))


def test_spec_with_auto_lays_out_and_draws_a_concrete_side() -> None:
    geo = _geo(_build(_spec("auto")))
    assert {label_side_of_style(geo.node_styles[n]) for n in _LABELS} <= {
        "bottom",
        "top",
        "right",
        "left",
    }
    assert "auto" not in _build(_spec("auto"))


def test_auto_stack_lint_clean_and_relayout_keeps_sides(tmp_path: Path) -> None:
    xml = _build(_spec("auto"))
    path = tmp_path / "01-ls.drawio"
    path.write_text(xml, encoding="utf-8")
    (art,) = parse_artifacts(str(path))
    found = lint(art)["findings"]
    assert not [f for f in found if f["rule"] in ("node-overlap", "container-padding")]
    before = {n: label_side_of_style(s) for n, s in _geo(xml).node_styles.items()}
    after = {n: label_side_of_style(s) for n, s in _geo(relayout_text(xml)).node_styles.items()}
    assert {k: after[k] for k in _LABELS} == {k: before[k] for k in _LABELS}


def test_auto_sizes_layout_like_bottom() -> None:
    a = layout(_spec("auto"), strict=False)
    b = layout(_spec("bottom"), strict=False)
    assert {k: (v.x, v.y) for k, v in a.nodes.items()} == {
        k: (v.x, v.y) for k, v in b.nodes.items()
    }


def test_unknown_value_is_still_a_spec_error() -> None:
    with pytest.raises(SpecError, match="label_side"):
        layout(_spec("automatic"), strict=False)


def test_build_diagram_resolves_auto_in_the_document() -> None:
    xml = _doc(*_star(("bottom",)))
    assert label_side_of_style(_geo(xml).node_styles["hub"]) == "right"
    assert "auto" not in xml
