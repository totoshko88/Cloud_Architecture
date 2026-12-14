"""``rule-engine-relayout`` recovers the per-edge fields 1.20.0 added.

``Edge.unconfirmed`` / ``Edge.peering`` / ``Edge.label_pos`` are written by
``edge_cell`` as style tokens and the label geometry's ``x``. A relayout must
read them back, or it silently drops dashed/unconfirmed styling, the peering
head pair and a pinned marker position.
"""

from __future__ import annotations

import re

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from rule_engine.diagram_layout import Edge, Node, build_diagram, edge_cell
from rule_engine.relayout_cli import relayout_text

_NODE_STYLE = "image;html=1;aspect=fixed;verticalLabelPosition=bottom;verticalAlign=top"
_PAIRS = (("a", "b"), ("b", "c"), ("a", "c"))


def _render(node: Node, parent_id: str) -> str:
    return (
        f'        <mxCell id="{node.id}" value="{node.label}" style="{_NODE_STYLE}" '
        f'vertex="1" parent="{parent_id}">\n'
        f'          <mxGeometry x="{node.x}" y="{node.y}" width="78" height="78" '
        f'as="geometry" />\n        </mxCell>\n'
    )


def _build(flags: list[dict]) -> str:
    nodes = [
        Node(id=n, label=n, x=x, y=100, render=_render)
        for n, x in (("a", 100), ("b", 400), ("c", 700))
    ]
    edges = [
        Edge(
            id=f"e{i}",
            source=s,
            target=t,
            marker=str(i + 1),
            exit=(1.0, 0.5),
            entry=(0.0, 0.5),
            **f,
        )
        for i, ((s, t), f) in enumerate(zip(_PAIRS, flags))
    ]
    return build_diagram(
        diagram_id="rt",
        diagram_name="rt",
        title="t",
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. a", "2. b", "3. c"],
        legend_x=1000,
        page_w=1400,
        page_h=500,
        pinned_ids=(),
    )


def _edge_cells(xml: str) -> dict[str, str]:
    """``{edge id: full cell text}`` (style, value and geometry ``x``).

    ``x="0"`` is dropped: draw.io draws a label with no ``x`` and one at ``x="0"``
    at the same point (the route midpoint), and the geometry reader records both
    as "no pinned position". The marker slide can write ``x="0"`` (a pin whose
    slide ended on the midpoint); a relayout re-emits it as no ``x``.
    """
    return {
        m.group(1): m.group(0).replace(' x="0" relative=', " relative=")
        for m in re.finditer(r'<mxCell id="(e\d)"[^>]*edge="1".*?</mxCell>', xml, re.S)
    }


_FLAGS = [
    {"unconfirmed": True},
    {"peering": True},
    {"dashed": True, "label_pos": 0.25},
]


def test_relayout_keeps_unconfirmed_peering_label_pos():
    built = _build(_FLAGS)
    again = relayout_text(built)
    before, after = _edge_cells(built), _edge_cells(again)
    assert "overlay=unconfirmed" in after["e0"]
    assert "startArrow=none" in after["e1"] and "endArrow=none" in after["e1"]
    assert ' x="' in after["e2"] and ' x="' in before["e2"]  # pinned position kept
    assert before == after


def test_relayout_second_pass_is_stable_with_edge_fields():
    once = relayout_text(_build(_FLAGS))
    assert relayout_text(once) == once


@pytest.mark.parametrize("fields", _FLAGS)
def test_edge_flags_inverse_of_edge_cell(fields):
    """Every flag combination ``edge_cell`` writes is recovered by ``_edge_flags``."""
    from rule_engine.drawio_model import parse_drawio
    from rule_engine.geometry import build_geometry
    from rule_engine.relayout_cli import _edge_flags

    e = Edge(id="e0", source="a", target="b", marker="1", **fields)
    xml = (
        '<mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
        + "".join(
            f'<mxCell id="{n}" value="{n}" vertex="1" parent="1"><mxGeometry x="{x}" '
            'y="0" width="78" height="78" as="geometry"/></mxCell>'
            for n, x in (("a", 0), ("b", 300))
        )
        + edge_cell(e)
        + "</root></mxGraphModel>"
    )
    page = parse_drawio(xml.encode(), path="x")[0]
    geo = build_geometry(page)
    got = _edge_flags(page.cells["e0"].style, geo.edges[0])
    assert got["unconfirmed"] == fields.get("unconfirmed", False)
    assert got["peering"] == fields.get("peering", False)
    assert got["label_pos"] == fields.get("label_pos")


_flag_sets = st.fixed_dictionaries(
    {
        "dashed": st.booleans(),
        "unconfirmed": st.booleans(),
        "peering": st.booleans(),
        "label_pos": st.one_of(st.none(), st.integers(1, 19).map(lambda i: i / 20)),
    }
)


@example(
    flags=[
        {"dashed": False, "unconfirmed": False, "peering": False, "label_pos": 0.85},
        {"dashed": False, "unconfirmed": False, "peering": False, "label_pos": None},
        {"dashed": False, "unconfirmed": False, "peering": False, "label_pos": 0.4},
    ]
)
@given(st.lists(_flag_sets, min_size=3, max_size=3))
def test_property_relayout_roundtrip_keeps_edge_fields(flags):
    built = _build(flags)
    assert _edge_cells(relayout_text(built)) == _edge_cells(built)
