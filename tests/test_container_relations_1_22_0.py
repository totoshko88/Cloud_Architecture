"""Container relations and attachments (FB-65, FB-117, 1.22.0).

* A container edge whose straight run cuts a node (a regional service beside the
  source VPC) is routed through the margin lanes instead, from the source's
  bottom face to the target's left face.
* ``node-connectivity`` counts a container edge as attaching the nodes inside it.
* ``Node.attachments`` draws small tag cells that every parser skips.

No icon pack is needed: nodes render with a plain style.
"""

from __future__ import annotations

from rule_engine import geometry as geo
from rule_engine.constants import ATTACHMENT_PREFIX, is_node_decoration
from rule_engine.diagram_layout import Boundary, Edge, Node, build_diagram
from rule_engine.drawio_model import parse_drawio
from rule_engine.geometry import Box, segment_crosses_box
from rule_engine.layout import DiagramSpec, layout
from rule_engine.layout.model import ContainerSpec, EdgeSpec, NodeSpec
from rule_engine.layout.routers import detour_container_edge

_STYLE = "image;html=1;aspect=fixed;verticalLabelPosition=bottom;verticalAlign=top"


def _two_region_spec(peer_target: str = "vpc-b") -> DiagramSpec:
    nodes = (
        NodeSpec(
            id="ec2a",
            role="compute_instance",
            lane="workers",
            region="a",
            slot=0,
            scope="network",
            container="vpc-a",
        ),
        NodeSpec(
            id="s3a", role="object_store", lane="data", region="a", slot=0, container="region-a"
        ),
        NodeSpec(
            id="ec2b",
            role="compute_instance",
            lane="workers",
            region="b",
            slot=0,
            scope="network",
            container="vpc-b",
        ),
        NodeSpec(
            id="s3b", role="object_store", lane="data", region="b", slot=0, container="region-b"
        ),
    )
    cs = (
        ContainerSpec(id="acct", kind="account", region="", parent=None, label_key="account"),
        ContainerSpec(id="region-a", kind="region", region="a", parent="acct", label_key="region"),
        ContainerSpec(id="vpc-a", kind="vpc", region="a", parent="region-a", label_key="vpc"),
        ContainerSpec(id="region-b", kind="region", region="b", parent="acct", label_key="region"),
        ContainerSpec(id="vpc-b", kind="vpc", region="b", parent="region-b", label_key="vpc"),
    )
    edges = (
        EdgeSpec(id="e1", source="ec2a", target="s3a", marker="1"),
        EdgeSpec(id="peer", source="vpc-a", target=peer_target, marker="2", peering=True),
    )
    return DiagramSpec(
        diagram_id="t",
        diagram_name="t",
        axis="north-south",
        nodes=nodes,
        edges=edges,
        containers=cs,
        flow_lines=("Flow", "1. a", "2. peer"),
        title="aws t — 1 / r | 2026-10-19 | v1",
    )


def _polyline(placed, edge_id: str):
    pe = next(e for e in placed.edges if e.spec.id == edge_id)
    src, tgt = placed.containers[pe.spec.source], placed.containers[pe.spec.target]
    a = (src.x + pe.exit[0] * src.w, src.y + pe.exit[1] * src.h)
    b = (tgt.x + pe.entry[0] * tgt.w, tgt.y + pe.entry[1] * tgt.h)
    return pe, [a, *pe.points, b]


def test_vpc_to_vpc_edge_avoids_the_regional_node_between_them():
    placed = layout(_two_region_spec(), strict=False)
    pe, poly = _polyline(placed, "peer")
    for nid in ("s3a", "ec2a", "s3b", "ec2b"):
        assert not any(
            segment_crosses_box(p, q, placed.nodes[nid])
            for p, q in zip(poly, poly[1:], strict=False)
        ), nid
    # Leaves the VPC (not the region) from its bottom face, enters the target VPC's left face.
    assert pe.exit == (0.5, 1.0) and pe.entry == (0.0, 0.5)
    vpc_a = placed.containers["vpc-a"]
    assert abs(poly[0][1] - vpc_a.bottom) < 1.0
    # Every leg is axis-aligned (the contact fraction is grid-resolved at build time).
    assert all(
        abs(p[0] - q[0]) <= 1.0 or abs(p[1] - q[1]) <= 1.0
        for p, q in zip(poly, poly[1:], strict=False)
    )


def test_clean_container_edge_keeps_the_default_route():
    # No node between the two VPCs: the detour never applies.
    spec = _two_region_spec()
    nodes = tuple(n for n in spec.nodes if n.id in ("ec2a", "ec2b"))
    spec = DiagramSpec(**{**spec.__dict__, "nodes": nodes, "edges": (spec.edges[1],)})
    placed = layout(spec, strict=False)
    pe, _ = _polyline(placed, "peer")
    assert pe.exit == (1.0, 0.5) and pe.entry == (0.0, 0.5)


def test_detour_declines_without_a_margin_or_when_it_would_cross():
    src, tgt = Box("s", 0, 0, 100, 100), Box("t", 400, 0, 100, 100)
    parent_a, parent_b = Box("pa", -30, -30, 200, 200), Box("pb", 370, -30, 200, 200)
    assert detour_container_edge(src, tgt, None, parent_b, []) is None  # no source parent
    assert detour_container_edge(src, tgt, parent_a, None, []) is None  # no target parent
    assert detour_container_edge(tgt, src, parent_b, parent_a, []) is None  # target to the left
    found = detour_container_edge(src, tgt, parent_a, parent_b, [])
    assert found is not None and found[0] == (0.5, 1.0) and found[1] == (0.0, 0.5)
    blocker = Box("n", 100, 105, 300, 20)  # sits on the bottom lane
    assert detour_container_edge(src, tgt, parent_a, parent_b, [blocker]) is None


def _render(node: Node, parent_id: str) -> str:
    return (
        f'        <mxCell id="{node.id}" value="{node.label}" style="{_STYLE}" '
        f'vertex="1" parent="{parent_id}">\n'
        f'          <mxGeometry x="{node.x}" y="{node.y}" width="78" height="78" '
        'as="geometry" />\n        </mxCell>\n'
    )


_BOX = (
    "rounded=0;whiteSpace=wrap;html=1;dashed=1;fillColor=none;strokeColor=#666666;"
    "fontColor=#333333;verticalAlign=top;align=left;spacingLeft=6;fontSize=12"
)


def _geometry(nodes: list[Node], edges: list[Edge]):
    boundaries = [
        Boundary(id="va", label="va", x=60, y=60, w=240, h=240, style=_BOX),
        Boundary(id="vb", label="vb", x=500, y=60, w=240, h=240, style=_BOX),
    ]
    xml = build_diagram(
        diagram_id="t",
        diagram_name="t",
        title="aws t — 1 / r | 2026-10-19 | v1",
        boundaries=boundaries,
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. peer"],
        legend_x=900,
        page_w=1300,
        page_h=500,
        pinned_ids=(),
    )
    return xml, geo.build_geometry(parse_drawio(xml, path="t.drawio")[0])


def _nodes(**kw) -> list[Node]:
    return [
        Node(id="a", label="a", x=120, y=120, render=_render, **kw),
        Node(id="b", label="b", x=560, y=120, render=_render),
        Node(id="c", label="c", x=900, y=380, render=_render),
    ]


def test_container_edge_attaches_the_nodes_inside_it():
    edge = Edge(id="e1", source="va", target="vb", marker="1", exit=(1.0, 0.5), entry=(0.0, 0.5))
    _xml, g = _geometry(_nodes(), [edge])
    # a and b sit inside the two ends; c floats and stays reported.
    assert geo.check_node_connectivity(g) == ["c"]


def test_node_to_container_edge_attaches_the_target_members():
    edge = Edge(id="e1", source="a", target="vb", marker="1", exit=(1.0, 0.5), entry=(0.0, 0.5))
    _xml, g = _geometry(_nodes(), [edge])
    assert geo.check_node_connectivity(g) == ["c"]


def test_attachments_draw_decoration_cells_and_are_skipped_by_parsers():
    nodes = _nodes(attachments=("WAF", "GA"))
    xml, g = _geometry(nodes, [])
    ids = [f"{ATTACHMENT_PREFIX}a-0", f"{ATTACHMENT_PREFIX}a-1"]
    for cid in ids:
        assert f'id="{cid}"' in xml and is_node_decoration(cid)
        assert cid not in g.nodes
    assert set(g.nodes) == {"a", "b", "c"}
    # Distinct rows, so the tags never overprint each other.
    page = parse_drawio(xml, path="t.drawio")[0]
    ys = [page.cells[cid].geom.y for cid in ids]
    assert ys[1] > ys[0]


def test_no_attachments_is_byte_inert():
    plain = _geometry(_nodes(), [])[0]
    assert ATTACHMENT_PREFIX not in plain
    assert plain == _geometry(_nodes(attachments=()), [])[0]
