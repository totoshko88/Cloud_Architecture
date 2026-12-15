"""1.23.0 (FB-21, 37, 43, 47, 84, 98, 102, 105): ``Edge.trunk`` bus primitive.

* ``comb_edges`` builds a trunk group for a hand-pinned diagram; the group shares
  one contact on purpose, so ``exit-thirds`` / ``entry-thirds`` count it once.
* ``EdgeSpec.trunk`` routes a group as a comb inside ``layout()``; a spec with no
  trunk is untouched; a group that cannot be drawn keeps its routes and warns.
* The relationships JSON key, the style token and ``relayout`` carry the group.

No icon pack is needed: nodes render with a plain style.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine import geometry as geo
from rule_engine import layout_engine as le
from rule_engine.diagram_layout import (
    Edge,
    Node,
    build_diagram,
    comb_edges,
    comb_routes,
    edge_cell,
)
from rule_engine.drawio_model import parse_drawio
from rule_engine.layout.base import SpecError
from rule_engine.layout.model import DiagramSpec, EdgeSpec, NodeSpec
from rule_engine.relayout_cli import relayout_text

_STYLE = "image;html=1;aspect=fixed;verticalLabelPosition=bottom;verticalAlign=top"
_TITLE = "aws t — 1 / r | 2026-12-15 | v1"


def _render(node: Node, parent_id: str) -> str:
    return (
        f'        <mxCell id="{node.id}" value="{node.label}" style="{_STYLE}" '
        f'vertex="1" parent="{parent_id}">\n'
        f'          <mxGeometry x="{node.x}" y="{node.y}" width="78" height="78" '
        'as="geometry" />\n        </mxCell>\n'
    )


def _node(nid: str, x: int, y: int) -> Node:
    return Node(id=nid, label=nid, x=x, y=y, render=_render)


def _build(nodes: list[Node], edges: list[Edge]) -> str:
    return build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", *(f"{i + 1}. step" for i in range(len(edges)))],
        legend_x=1100,
        page_w=1500,
        page_h=700,
        pinned_ids=tuple(e.id for e in edges if e.trunk),
        respect_pins=True if any(e.trunk for e in edges) else None,
    )


def _geom(xml: str):
    return geo.build_geometry(parse_drawio(xml, path="t.drawio")[0])


def _hub_and_three() -> tuple[Node, list[Node]]:
    return _node("hub", 100, 240), [_node(f"t{i}", 500, 60 + 180 * i) for i in range(3)]


# ---------------------------------------------------------------- hand-pinned


def test_comb_edges_share_one_contact_and_pass_the_contact_rules():
    hub, targets = _hub_and_three()
    edges = comb_edges("bus", hub, targets, ["1", "2", "3"])
    assert {e.exit for e in edges} == {(1.0, 0.5)}
    assert {e.trunk for e in edges} == {"bus"}
    g = _geom(_build([hub, *targets], edges))
    assert geo.check_exit_thirds(g) == []
    assert geo.check_edge_direction(g) == []
    assert not geo.check_edge_routing(g)


def test_same_contacts_without_a_trunk_are_still_an_error():
    hub, targets = _hub_and_three()
    edges = [replace(e, trunk="") for e in comb_edges("bus", hub, targets, ["1", "2", "3"])]
    g = _geom(_build([hub, *targets], edges))
    assert any("exits-identical" in r for _n, r in geo.check_exit_thirds(g))


def test_fan_in_shares_the_hub_entry():
    hub = _node("hub", 700, 240)
    sources = [_node(f"s{i}", 100, 60 + 180 * i) for i in range(3)]
    edges = comb_edges("bus", hub, sources, ["1", "2", "3"], fan_in=True)
    assert {e.entry for e in edges} == {(0.0, 0.5)}
    g = _geom(_build([hub, *sources], edges))
    assert geo.check_entry_thirds(g) == []


def test_nested_bus_hub_is_a_branch_of_the_outer_bus():
    top = _node("top", 60, 240)
    mid = _node("mid", 500, 240)
    leaf_a, leaf_b = _node("la", 500, 60), _node("lb", 500, 420)
    outer = comb_edges("outer", top, [mid, leaf_a, leaf_b], ["1", "2", "3"])
    far = [_node("x", 900, 140), _node("y", 900, 340)]
    inner = comb_edges("inner", mid, far, ["4", "5"], ids=["i1", "i2"])
    nodes = [top, mid, leaf_a, leaf_b, *far]
    g = _geom(_build(nodes, [*outer, *inner]))
    assert geo.check_exit_thirds(g) == []
    assert geo.check_entry_thirds(g) == []


def test_comb_edges_reject_an_undrawable_group():
    hub = _node("hub", 100, 240)
    with pytest.raises(ValueError, match="no-room"):
        comb_edges("bus", hub, [_node("a", 150, 60), _node("b", 150, 400)], ["1", "2"])
    with pytest.raises(ValueError, match="at least two"):
        comb_edges("bus", hub, [_node("a", 500, 60)], ["1"])
    with pytest.raises(ValueError, match="blocked"):
        comb_edges(
            "bus",
            hub,
            [_node("a", 500, 60), _node("b", 500, 420)],
            ["1", "2"],
            obstacles=[_node("wall", 300, 70)],
        )


def test_vertical_comb_drops_through_a_horizontal_bus():
    hub = _node("hub", 500, 60)
    kids = [_node(f"k{i}", 100 + 400 * i, 400) for i in range(3)]
    edges = comb_edges("bus", hub, kids, ["1", "2", "3"], vertical=True)
    assert {e.exit for e in edges} == {(0.5, 1.0)}
    assert all(e.entry == (0.5, 0.0) for e in edges)


def test_trunk_id_charset_and_style_token():
    with pytest.raises(ValueError, match="trunk"):
        Edge(id="e", source="a", target="b", marker="1", trunk="a b")
    assert "trunk=bus;" in edge_cell(Edge(id="e", source="a", target="b", marker="1", trunk="bus"))
    assert "trunk=" not in edge_cell(Edge(id="e", source="a", target="b", marker="1"))


def test_relayout_keeps_the_trunk_group():
    hub, targets = _hub_and_three()
    xml = _build([hub, *targets], comb_edges("bus", hub, targets, ["1", "2", "3"]))
    again = relayout_text(xml, path="t.drawio")
    cells = [c for c in parse_drawio(again, path="t.drawio")[0].cells.values() if c.edge]
    assert {c.style_map.get("trunk") for c in cells} == {"bus"}
    assert again == relayout_text(again, path="t.drawio")


# ---------------------------------------------------------------- layout()


def _spec(axis: str = "left-right", n: int = 3, fan_in: bool = False, trunk: str = "g"):
    if fan_in:
        nodes = (NodeSpec("hub", "fn", "workers", "", 0),) + tuple(
            NodeSpec(f"t{i}", "obj", "edge", "", i) for i in range(n)
        )
        edges = tuple(
            EdgeSpec(f"e{i + 1}", f"t{i}", "hub", str(i + 1), trunk=trunk) for i in range(n)
        )
    else:
        nodes = (NodeSpec("hub", "fn", "workers", "", 0),) + tuple(
            NodeSpec(f"t{i}", "obj", "data", "", i) for i in range(n)
        )
        edges = tuple(
            EdgeSpec(f"e{i + 1}", "hub", f"t{i}", str(i + 1), trunk=trunk) for i in range(n)
        )
    flow = ("Flow", *(f"{i + 1}. s" for i in range(n)))
    return DiagramSpec("c", "c", axis, nodes, edges, (), flow, "c", order="manual")


@pytest.mark.parametrize("axis", ["left-right", "north-south"])
def test_layout_fan_out_shares_the_hub_contact(axis):
    placed = le.layout(_spec(axis))
    assert placed.layout_warnings == ()
    assert len({pe.exit for pe in placed.edges}) == 1
    assert len({tuple(pe.points[:1]) for pe in placed.edges if pe.points}) == 1


def test_comb_replaces_the_first_routings_findings_between_its_edges():
    placed = le.layout(_spec("north-south", n=5))
    assert placed.layout_warnings == ()


def test_layout_fan_in_shares_the_hub_entry():
    placed = le.layout(_spec("left-right", fan_in=True))
    assert placed.layout_warnings == ()
    assert len({pe.entry for pe in placed.edges}) == 1


def test_layout_without_trunk_is_untouched():
    plain = _spec()
    plain = replace(plain, edges=tuple(replace(e, trunk="") for e in plain.edges))
    placed = le.layout(plain)
    assert len({pe.exit for pe in placed.edges}) > 1 or any(
        pe.exit != (1.0, 0.5) for pe in placed.edges
    )


def test_undrawable_group_keeps_its_routes_and_warns():
    # Sources in a later lane than the hub: the comb would cross a sibling.
    spec = _spec("north-south", n=4, fan_in=True)
    spec = replace(
        spec,
        nodes=tuple(
            replace(n, lane="data") if n.id != "hub" else replace(n, slot=4) for n in spec.nodes
        ),
    )
    placed = le.layout(spec)
    assert any(w.startswith("trunk-skipped:g:") for w in placed.layout_warnings)
    assert len({pe.entry for pe in placed.edges}) > 1


def test_spec_errors():
    one = _spec(n=2)
    one = replace(one, edges=(one.edges[0], replace(one.edges[1], trunk="")))
    with pytest.raises(SpecError, match="at least two"):
        le.layout(one)
    mixed = _spec(n=3)
    mixed = replace(mixed, edges=(*mixed.edges[:2], replace(mixed.edges[2], source="t0")))
    with pytest.raises(SpecError, match="share one source"):
        le.layout(mixed)
    twice = _spec(n=4)
    twice = replace(
        twice,
        edges=tuple(replace(e, trunk="a" if i < 2 else "b") for i, e in enumerate(twice.edges)),
    )
    with pytest.raises(SpecError, match="one trunk"):
        le.layout(twice)


def test_relationships_json_trunk_key_reaches_the_edge_spec():
    from rule_engine.draw import _edges_from_relationships

    edges = _edges_from_relationships(
        [
            {"source": "a", "target": "b", "trunk": "g"},
            {"source": "a", "target": "c", "trunk": "g"},
            {"source": "b", "target": "c"},
        ],
        ["a", "b", "c"],
    )
    assert [e.trunk for e in edges] == ["g", "g", ""]


# ---------------------------------------------------------------- determinism


@settings(max_examples=12, deadline=None)
@given(
    n=st.integers(min_value=2, max_value=3),
    axis=st.sampled_from(["left-right", "north-south"]),
    fan_in=st.booleans(),
)
def test_layout_with_a_trunk_is_deterministic(n, axis, fan_in):
    spec = _spec(axis, n=n, fan_in=fan_in)
    a, b = le.layout(spec), le.layout(replace(spec))
    assert [(e.exit, e.entry, e.points) for e in a.edges] == [
        (e.exit, e.entry, e.points) for e in b.edges
    ]
    assert a.layout_warnings == b.layout_warnings


@settings(max_examples=40, deadline=None)
@given(
    dys=st.lists(st.integers(min_value=-6, max_value=6), min_size=2, max_size=5, unique=True),
    vertical=st.booleans(),
    fan_in=st.booleans(),
)
def test_comb_routes_are_deterministic_and_axis_aligned(dys, vertical, fan_in):
    hub = (400.0, 400.0, 78.0, 78.0)
    if vertical:
        others = [(400.0 + 160 * d, 800.0 if not fan_in else 0.0, 78.0, 78.0) for d in dys]
    else:
        others = [(900.0 if not fan_in else -200.0, 400.0 + 160 * d, 78.0, 78.0) for d in dys]
    first = comb_routes(hub, others, fan_in=fan_in, vertical=vertical)
    assert first == comb_routes(hub, others, fan_in=fan_in, vertical=vertical)
    if isinstance(first, str):
        return
    for start, end, pts in first:
        path = [start, *pts, end]
        assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(path, path[1:], strict=False))


@pytest.mark.parametrize(("axis", "fan_in"), [("left-right", False), ("north-south", False)])
def test_layout_to_lint_end_to_end(tmp_path, axis, fan_in):
    from rule_engine.cli import parse_artifacts
    from rule_engine.linter import lint

    placed = le.layout(_spec(axis, n=4, fan_in=fan_in))
    nodes = [_node(k, int(b.x), int(b.y)) for k, b in placed.nodes.items()]
    edges = [
        Edge(
            id=e.spec.id,
            source=e.spec.source,
            target=e.spec.target,
            marker=e.spec.marker,
            exit=e.exit,
            entry=e.entry,
            points=tuple(e.points),
            trunk=e.spec.trunk,
        )
        for e in placed.edges
    ]
    xml = build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", *(f"{i + 1}. s" for i in range(4))],
        legend_x=placed.legend_x,
        page_w=1500,
        page_h=900,
        pinned_ids=tuple(e.id for e in edges),
        respect_pins=True,
    )
    f = tmp_path / "t.drawio"
    f.write_text(xml, encoding="utf-8")
    rules = {
        x["rule"]
        for a in parse_artifacts(str(f))
        for x in lint(a)["findings"]
        if x["severity"] in ("ERROR", "CRITICAL", "WARNING")
    }
    assert rules <= {"companion-doc", "canvas-quality", "edge-crosses-label", "marker-collision"}, (
        rules
    )
