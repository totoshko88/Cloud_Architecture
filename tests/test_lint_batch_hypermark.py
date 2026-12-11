"""Lint-only reasons from the Hypermark feedback (FB-HM-4, 12, 13).

All three are WARNINGs on a new reason of an existing rule; the engine's repair
passes do not read them, so layout bytes are unchanged.
"""

from __future__ import annotations

from rule_engine import geometry as geo
from rule_engine.geometry import Box, DiagramGeometry, EdgeGeom
from rule_engine.linter import Artifact, Severity, lint


def _findings(g, rule, cls="flow"):
    art = Artifact(kind="diagram", node_names=sorted(g.nodes), geometry=g, diagram_class=cls)
    return [f for f in lint(art)["findings"] if f["rule"] == rule]


def _fan_in(second_x: float):
    g = DiagramGeometry()
    g.nodes["s1"] = Box("s1", 0, 0, 78, 78)
    g.nodes["s2"] = Box("s2", 0, 100, 78, 78)
    g.nodes["t"] = Box("t", 800, 300, 78, 78)
    for eid, src, pts in (
        ("e1", "s1", [(700, 39), (700, 339)]),
        ("e2", "s2", [(second_x, 139), (second_x, 339)]),
    ):
        g.edges.append(
            EdgeGeom(
                id=eid,
                source=src,
                target="t",
                orthogonal=True,
                exit=(1.0, 0.5),
                entry=(0.0, 0.5),
                points=pts,
            )
        )
    return g


def test_fan_in_long_side_by_side_run_is_reported():
    g = _fan_in(714)
    assert geo.collinear_edge_findings(g) == []  # engine view unchanged
    assert geo.fan_trunk_long_runs(g) == [("e1", "e2", 200.0)]
    hits = _findings(g, "collinear-edges")
    assert [h["reason"] for h in hits] == ["fan-trunk-long:1"]
    assert hits[0]["severity"] == Severity.WARNING.value


def test_fan_in_apart_or_short_is_clean():
    assert geo.fan_trunk_long_runs(_fan_in(740)) == []  # lanes two steps apart
    g = _fan_in(714)
    g.nodes["s2"] = Box("s2", 0, 261, 78, 78)  # exits at y=300
    g.edges[1].points = [(714, 300), (714, 339)]  # 39px side by side only
    assert geo.fan_trunk_long_runs(g) == []


def _loop(extent: float):
    g = DiagramGeometry()
    g.nodes["s"] = Box("s", 600, 100, 78, 78)
    g.nodes["t"] = Box("t", 0, 300, 78, 78)
    pts = [(678 + extent, 139), (678 + extent, 0), (-extent, 0), (-extent, 339)]
    g.edges.append(
        EdgeGeom(
            id="e1",
            source="s",
            target="t",
            orthogonal=True,
            exit=(1.0, 0.5),
            entry=(0.0, 0.5),
            points=pts,
        )
    )
    return g


def test_route_wrap_reported_under_detour_hook():
    g = _loop(100)
    assert geo.check_detour_hook(g) == []  # ratio test passes it
    assert geo.check_route_wraps(g) == [("e1", "route-wraps-left-right-top")]
    hits = _findings(g, "detour-hook")
    assert [h["reason"] for h in hits] == ["route-wraps-left-right-top"]


def test_small_overshoot_is_not_a_wrap():
    assert geo.check_route_wraps(_loop(10)) == []


def _caption_case(node_y: float):
    g = DiagramGeometry()
    g.containers["c"] = Box("c", 0, 260, 600, 300)
    g.container_labels["c"] = "vpc-a"
    g.container_styles["c"] = "rounded=0;align=left;verticalAlign=top;fontSize=12;"
    g.nodes["n"] = Box("n", 20, node_y, 78, 78)
    g.node_labels["n"] = "metadata-coordinator"
    return g


def test_node_caption_over_container_caption():
    g = _caption_case(180)  # icon ends at 258, caption band reaches 288
    assert geo.check_node_caption_over_container_caption(g) == [("n", "c")]
    hits = _findings(g, "container-padding", "landscape")
    over = [h for h in hits if h["reason"] == "node-caption-over-container-caption"]
    assert len(over) == 1
    assert over[0]["severity"] == Severity.WARNING.value  # no escalation


def test_caption_clear_of_container_caption():
    assert geo.check_node_caption_over_container_caption(_caption_case(100)) == []
