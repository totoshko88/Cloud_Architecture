"""1.21.0 (FB-FDE-16): first-class ``optional`` overlay term."""
from __future__ import annotations

from pathlib import Path

from rule_engine import diagram_layout as dl
from rule_engine.cli import parse_artifacts
from rule_engine.linter import lint

_LAMBDA = dl.builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;"
    "fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"
)
_TITLE = "aws t — 111122223333 / eu-central-1 | 2026-11-25 | v1"


def _node(overlay="optional", nid="a"):
    return dl.Node(nid, "Cache", 120, 150, render=_LAMBDA, overlay=overlay)


def test_optional_is_a_shaped_term_with_own_pattern():
    assert "optional" in dl.OVERLAY_TERMS
    pats = {t: dl._OVERLAY_SHAPE[t] for t in dl.OVERLAY_TERMS}
    assert sum(1 for v in pats.values() if v == pats["optional"]) == 1
    assert pats["optional"] != pats["unconfirmed"]


def test_optional_legend_line_names_the_term():
    lines = dl.overlay_legend_lines([_node()])
    assert len(lines) == 1
    assert lines[0].startswith("optional = ")
    assert lines[0] != dl.OVERLAY_LEGEND_LINES["unconfirmed"]


def test_optional_node_gets_ring_and_token():
    assert "overlay=optional" in dl.overlay_suffix(_node())
    ring = dl.overlay_ring_cell(_node())
    assert ring and "dashPattern=3 5" in ring


def test_built_diagram_passes_overlay_rules(tmp_path: Path):
    nodes = [dl.Node("b", "api", 340, 150, render=_LAMBDA), _node()]
    acct = dl.Boundary(id="boundary-acct", label="Account 111122223333",
                       x=60, y=60, w=760, h=260, stroke="#CD2264")
    legend = list(dl.legend_lines_for([])) + list(dl.overlay_legend_lines(nodes))
    edges = [dl.Edge(id="e1", source="b", target="a", marker="1")]
    text = dl.build_diagram(
        diagram_id="t", diagram_name="t", title=_TITLE, boundaries=[acct],
        nodes=nodes, edges=edges, flow_lines=["Flow", "1. step"],
        legend_x=900, legend_lines=legend, page_w=1400, page_h=500,
    )
    path = tmp_path / "01-t.drawio"
    path.write_text(text, encoding="utf-8")
    (art,) = parse_artifacts(str(path))
    rules = {f["rule"] for f in lint(art)["findings"]}
    assert "overlay-rendered" not in rules
    assert "overlay-legend-coverage" not in rules
