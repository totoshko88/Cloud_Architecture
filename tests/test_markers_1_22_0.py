"""Markers on nodes and containers (FB-31, FB-41, FB-48, FB-57, FB-63, 1.22.0).

* ``Node.markers`` / ``Boundary.markers`` draw letter or number discs that every
  parser skips; an empty tuple emits nothing (byte-inert).
* The ``node-marker`` lint rule (WARNING) reports an over-long, duplicated or
  undocumented marker; ``flow-step-undrawn`` counts a numeric node marker as the
  drawing of its step.
* ``relayout`` keeps the markers; the layout specs carry them to the builder.

No icon pack is needed: nodes render with a plain style.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine import geometry as geo
from rule_engine.cli import parse_artifacts
from rule_engine.constants import (
    BOX_MARKER_PREFIX,
    NODE_MARKER_PREFIX,
    is_node_decoration,
)
from rule_engine.diagram_layout import (
    MARKER_MAX_CHARS,
    Boundary,
    Edge,
    Node,
    build_diagram,
    marker_cells,
)
from rule_engine.drawio_model import parse_drawio
from rule_engine.layout.model import ContainerSpec, NodeSpec
from rule_engine.linter import lint
from rule_engine.relayout_cli import relayout_text

_STYLE = "image;html=1;aspect=fixed;verticalLabelPosition=bottom;verticalAlign=top"
_BOX = (
    "rounded=0;whiteSpace=wrap;html=1;dashed=1;fillColor=none;strokeColor=#666666;"
    "fontColor=#333333;verticalAlign=top;align=left;spacingLeft=6;fontSize=12"
)
_TITLE = "aws t — 1 / r | 2026-10-19 | v1"


def _render(node: Node, parent_id: str) -> str:
    return (
        f'        <mxCell id="{node.id}" value="{node.label}" style="{_STYLE}" '
        f'vertex="1" parent="{parent_id}">\n'
        f'          <mxGeometry x="{node.x}" y="{node.y}" width="78" height="78" '
        'as="geometry" />\n        </mxCell>\n'
    )


def _build(
    nodes: list[Node],
    boundaries: list[Boundary] | None = None,
    edges: list[Edge] | None = None,
    flow: list[str] | None = None,
) -> str:
    return build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=boundaries or [],
        nodes=nodes,
        edges=edges or [],
        flow_lines=flow or ["Flow"],
        legend_x=900,
        page_w=1300,
        page_h=500,
        pinned_ids=(),
    )


def _nodes(**kw) -> list[Node]:
    return [
        Node(id="a", label="a", x=120, y=120, render=_render, **kw),
        Node(id="b", label="b", x=560, y=120, render=_render),
    ]


def _cells(xml: str):
    return parse_drawio(xml, path="t.drawio")[0].cells


def _findings(tmp_path, xml: str) -> dict[str, list]:
    f = tmp_path / "t.drawio"
    f.write_text(xml, encoding="utf-8")
    out: dict[str, list] = {}
    for a in parse_artifacts(str(f)):
        for x in lint(a)["findings"]:
            out.setdefault(x["rule"], []).append(x)
    return out


def test_node_markers_are_decoration_cells_on_the_icon_corner():
    xml = _build(_nodes(markers=("1", "A")))
    cells = _cells(xml)
    ids = [f"{NODE_MARKER_PREFIX}a-0", f"{NODE_MARKER_PREFIX}a-1"]
    for cid, text in zip(ids, ("1", "A"), strict=True):
        assert cells[cid].label == text and is_node_decoration(cid)
    g0, g1 = (cells[c].geom for c in ids)
    # The first disc is centred on the icon's top-left corner; the second sits right of it.
    assert (g0.x + g0.w / 2, g0.y + g0.h / 2) == (120, 120)
    assert g1.x >= g0.x + g0.w
    assert g1.y == g0.y


def test_markers_are_skipped_by_the_geometry_parser():
    xml = _build(_nodes(markers=("1",)), [Boundary("va", "va", 60, 60, 240, 240, style=_BOX)])
    g = geo.build_geometry(parse_drawio(xml, path="t.drawio")[0])
    assert set(g.nodes) == {"a", "b"}
    assert set(g.containers) == {"va"}


def test_boundary_markers_hang_on_the_top_right_corner():
    b = Boundary("va", "va", 60, 60, 240, 240, style=_BOX, markers=("T1", "T2"))
    cells = _cells(_build(_nodes(), [b]))
    g0, g1 = (cells[f"{BOX_MARKER_PREFIX}va-{i}"].geom for i in (0, 1))
    assert g0.x + g0.w / 2 == 300 and g0.y + g0.h / 2 == 60
    assert g1.x + g1.w <= g0.x  # the second stacks to the left


def test_boundary_markers_survive_caption_fitting():
    # A long caption makes build_diagram rebuild the Boundary (wrap / widen).
    label = "a very long container caption that cannot fit in the narrow box " * 2
    b = Boundary("va", label, 60, 60, 160, 240, style=_BOX, markers=("X",))
    xml = _build(_nodes(), [b])
    assert f'id="{BOX_MARKER_PREFIX}va-0"' in xml


def test_empty_markers_are_byte_inert():
    plain = _build(_nodes())
    assert NODE_MARKER_PREFIX not in plain and BOX_MARKER_PREFIX not in plain
    assert plain == _build(_nodes(markers=()))
    assert plain == _build(_nodes(markers=("", "  ")))


def test_markers_never_recolour_the_node_cell():
    base = _cells(_build(_nodes()))["a"].style
    assert _cells(_build(_nodes(markers=("1",))))["a"].style == base


def test_attachments_clear_the_marker_disc():
    cells = _cells(_build(_nodes(markers=("1",), attachments=("WAF",))))
    disc = cells[f"{NODE_MARKER_PREFIX}a-0"].geom
    tag = cells["attach-a-0"].geom
    assert tag.y >= disc.y + disc.h


def test_marker_text_is_escaped():
    xml = _build(_nodes(markers=('<&">',)))
    ET.fromstring(xml)  # still well-formed
    assert _cells(xml)[f"{NODE_MARKER_PREFIX}a-0"].label == '<&">'


def test_lint_reports_undocumented_duplicate_and_too_long(tmp_path):
    nodes = [
        Node(id="a", label="a", x=120, y=120, render=_render, markers=("1", "ABCDEF")),
        Node(id="b", label="b", x=560, y=120, render=_render, markers=("1",)),
    ]
    found = _findings(tmp_path, _build(nodes, flow=["Flow", "2. only step two"]))
    reasons = {x["reason"] for x in found["node-marker"]}
    assert {x["severity"] for x in found["node-marker"]} == {"WARNING"}
    assert any(r.startswith("too-long:") and "ABCDEF" in r for r in reasons)
    assert any(r.startswith("duplicate:1") for r in reasons)
    assert any(r.startswith("undocumented:") and "ABCDEF" in r for r in reasons)


def test_lint_is_quiet_for_documented_letter_and_number_markers(tmp_path):
    nodes = [
        Node(id="a", label="a", x=120, y=120, render=_render, markers=("1",)),
        Node(id="b", label="b", x=560, y=120, render=_render, markers=("A",)),
    ]
    flow = ["Flow", "1. Start here", "A. Tier note"]
    found = _findings(tmp_path, _build(nodes, flow=flow))
    assert "node-marker" not in found
    # The step is a node property, so flow-step-undrawn counts the node marker.
    assert "flow-step-undrawn" not in found


def test_lint_flags_a_node_marker_that_repeats_an_edge_marker(tmp_path):
    nodes = [
        Node(id="a", label="a", x=120, y=120, render=_render, markers=("1",)),
        Node(id="b", label="b", x=560, y=120, render=_render),
    ]
    edge = Edge(id="e1", source="a", target="b", marker="1", exit=(1.0, 0.5), entry=(0.0, 0.5))
    found = _findings(tmp_path, _build(nodes, edges=[edge], flow=["Flow", "1. go"]))
    assert any(x["reason"].startswith("duplicate:1") for x in found["node-marker"])


def test_flow_step_undrawn_still_fires_without_a_node_marker(tmp_path):
    found = _findings(tmp_path, _build(_nodes(), flow=["Flow", "1. nowhere"]))
    assert "flow-step-undrawn" in found


def test_relayout_keeps_node_and_container_markers():
    b = Boundary("va", "va", 60, 60, 300, 240, style=_BOX, markers=("T",))
    xml = _build(_nodes(markers=("1", "B")), [b])
    out = relayout_text(xml)
    cells = _cells(out)
    assert cells[f"{NODE_MARKER_PREFIX}a-0"].label == "1"
    assert cells[f"{NODE_MARKER_PREFIX}a-1"].label == "B"
    assert cells[f"{BOX_MARKER_PREFIX}va-0"].label == "T"


def test_layout_specs_default_to_no_markers():
    n = NodeSpec(id="x", role="compute_instance", lane="workers", region="a", slot=0)
    c = ContainerSpec(id="c", kind="account", region="", parent=None, label_key="account")
    assert n.markers == () and c.markers == ()


def test_draw_forwards_node_and_container_markers():
    from dataclasses import replace

    from rule_engine import draw_cli
    from rule_engine.layout import layout

    from .test_container_relations_1_22_0 import _two_region_spec

    spec = _two_region_spec()
    spec = replace(
        spec,
        nodes=tuple(replace(n, markers=("1",)) if n.id == "ec2a" else n for n in spec.nodes),
        containers=tuple(
            replace(c, markers=("A",)) if c.id == "acct" else c for c in spec.containers
        ),
    )
    placed = layout(spec)
    boundaries = draw_cli._boundaries_from(placed, "aws", {})
    assert {b.id: b.markers for b in boundaries}["acct"] == ("A",)
    assert {b.id: b.markers for b in boundaries}["vpc-a"] == ()


@settings(max_examples=60, deadline=None)
@given(
    texts=st.lists(
        st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=8),
        max_size=6,
    )
)
def test_property_marker_cells_are_well_formed_and_one_per_nonblank_text(texts):
    out = marker_cells("o", texts, 100, 100)
    kept = [c for c in ("".join(ch for ch in t if ch.isprintable()).strip() for t in texts) if c]
    if not kept:
        assert out == ""
        return
    root = ET.fromstring(f"<r>{out}</r>")
    cells = root.findall("mxCell")
    ids = [c.get("id") for c in cells]
    assert len(ids) == len(set(ids)) == len(kept)
    assert all(i.startswith(NODE_MARKER_PREFIX) for i in ids)
    assert [c.get("value") for c in cells] == kept
    xs = [float(c.find("mxGeometry").get("x")) for c in cells]
    assert xs == sorted(xs)


def test_marker_max_chars_is_four():
    assert MARKER_MAX_CHARS == 4
