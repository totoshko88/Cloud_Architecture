"""Edge modes and the control edge style (FB-07, 25, 62, 85, 115, 1.22.0).

* ``Edge.mode`` (pull / return / loop) exempts that edge from ``edge-direction``
  and the ``back-edges`` count; an unmarked edge is judged as before.
* ``edge-mode-legend`` (WARNING) wants the term in the Legend.
* ``Edge.control`` draws a dotted line distinct from dashed / peering / unconfirmed.
* An edge with no mode or control emits no new token (byte-inert); relayout keeps both.

No icon pack is needed: nodes render with a plain style.
"""

from __future__ import annotations

import pytest

from rule_engine import geometry as geo
from rule_engine.cli import parse_artifacts
from rule_engine.diagram_layout import (
    EDGE_MODE_LEGEND_LINES,
    Edge,
    Node,
    build_diagram,
    edge_cell,
    edge_mode_legend_lines,
)
from rule_engine.drawio_model import parse_drawio
from rule_engine.edge_metrics import back_edges
from rule_engine.linter import lint
from rule_engine.relayout_cli import relayout_text

_STYLE = "image;html=1;aspect=fixed;verticalLabelPosition=bottom;verticalAlign=top"
_TITLE = "aws t — 1 / r | 2026-10-19 | v1"


def _render(node: Node, parent_id: str) -> str:
    return (
        f'        <mxCell id="{node.id}" value="{node.label}" style="{_STYLE}" '
        f'vertex="1" parent="{parent_id}">\n'
        f'          <mxGeometry x="{node.x}" y="{node.y}" width="78" height="78" '
        'as="geometry" />\n        </mxCell>\n'
    )


def _nodes() -> list[Node]:
    return [
        Node(id="a", label="a", x=120, y=120, render=_render),
        Node(id="b", label="b", x=560, y=120, render=_render),
    ]


# A leftward edge b -> a that exits b's left face and enters a's right face.
def _back(**kw) -> Edge:
    return Edge(
        id="e1", source="b", target="a", marker="1", exit=(0.0, 0.5), entry=(1.0, 0.5), **kw
    )


def _build(edge: Edge, legend: tuple[str, ...] | None = None) -> str:
    return build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[],
        nodes=_nodes(),
        edges=[edge],
        flow_lines=["Flow", "1. b answers a"],
        legend_lines=legend,
        legend_x=900,
        page_w=1300,
        page_h=500,
        pinned_ids=("e1",),
    )


def _rules(tmp_path, xml: str) -> dict[str, list]:
    f = tmp_path / "t.drawio"
    f.write_text(xml, encoding="utf-8")
    out: dict[str, list] = {}
    for a in parse_artifacts(str(f)):
        for x in lint(a)["findings"]:
            out.setdefault(x["rule"], []).append(x)
    return out


def _geom(xml: str):
    return geo.build_geometry(parse_drawio(xml, path="t.drawio")[0])


def test_unmarked_backward_edge_still_breaks_the_contract():
    g = _geom(_build(_back()))
    assert [e for e, _r in geo.check_edge_direction(g)] == ["e1"]
    assert back_edges(g)[0] == ["e1"]


@pytest.mark.parametrize("mode", ["pull", "return", "loop"])
def test_moded_edge_is_exempt_for_that_edge_only(mode):
    g = _geom(_build(_back(mode=mode)))
    assert g.edges[0].mode == mode
    assert geo.check_edge_direction(g) == []
    assert back_edges(g) == ([], 1)


def test_invalid_mode_and_control_combinations_raise():
    with pytest.raises(ValueError, match="mode"):
        Edge(id="e", source="a", target="b", marker="1", mode="zigzag")
    with pytest.raises(ValueError, match="control"):
        Edge(id="e", source="a", target="b", marker="1", control=True, unconfirmed=True)


def test_plain_edge_emits_no_new_token():
    cell = edge_cell(Edge(id="e", source="a", target="b", marker="1"))
    assert "edgemode" not in cell and "edgekind" not in cell and "dashed" not in cell


def test_control_is_dotted_and_distinct_from_the_other_dashed_styles():
    ctl = edge_cell(Edge(id="e", source="a", target="b", marker="1", control=True))
    unc = edge_cell(Edge(id="e", source="a", target="b", marker="1", unconfirmed=True))
    assert "dashed=1;dashPattern=1 3;edgekind=control;" in ctl
    assert "dashPattern=8 8" in unc and "edgekind" not in unc


def test_mode_without_legend_line_warns_and_with_it_does_not(tmp_path):
    bare = _rules(tmp_path, _build(_back(mode="return"), legend=("Legend", "solid = flow")))
    assert [h["severity"] for h in bare["edge-mode-legend"]] == ["WARNING"]
    assert bare["edge-mode-legend"][0]["reason"] == "undocumented:return"
    assert "edge-direction" not in bare
    auto = _rules(tmp_path, _build(_back(mode="return")))
    assert "edge-mode-legend" not in auto


def test_control_needs_its_legend_line(tmp_path):
    e = Edge(id="e1", source="a", target="b", marker="1", control=True)
    assert "edge-mode-legend" in _rules(tmp_path, _build(e, legend=("Legend", "solid = flow")))
    assert "edge-mode-legend" not in _rules(tmp_path, _build(e))


def test_legend_lines_helper_is_ordered_and_empty_by_default():
    assert edge_mode_legend_lines([Edge(id="e", source="a", target="b", marker="1")]) == ()
    edges = [
        Edge(id="e", source="a", target="b", marker="1", control=True),
        Edge(id="f", source="a", target="b", marker="2", mode="loop"),
    ]
    assert edge_mode_legend_lines(edges) == (
        EDGE_MODE_LEGEND_LINES["control"],
        EDGE_MODE_LEGEND_LINES["loop"],
    )


def test_relayout_keeps_mode_and_control():
    xml = _build(_back(mode="pull", control=True))
    again = relayout_text(xml, path="t.drawio")
    cell = next(c for c in parse_drawio(again, path="t.drawio")[0].cells.values() if c.edge)
    assert cell.style_map.get("edgemode") == "pull"
    assert cell.style_map.get("edgekind") == "control"
