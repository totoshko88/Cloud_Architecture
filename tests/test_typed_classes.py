"""``diagram_class: topology | comparison`` (1.20.0): opt-in classes, panel rule."""

from __future__ import annotations

from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from rule_engine import linter
from rule_engine.cli import parse_artifacts
from rule_engine.linter import lint
from rule_engine.typed_classes import (
    COMPARISON_PANEL_NODE_CAP,
    TOPOLOGY_NODE_CAP,
    over_cap_panels,
    panel_node_counts,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "typed"


def _findings(name: str) -> dict[str, dict]:
    art = parse_artifacts(str(FIXTURES / f"{name}.drawio"))[0]
    return {f["rule"]: f for f in lint(art)["findings"]}


def _blocking(name: str) -> list[str]:
    art = parse_artifacts(str(FIXTURES / f"{name}.drawio"))[0]
    return [f["rule"] for f in lint(art)["findings"] if f["severity"] in ("ERROR", "CRITICAL")]


def test_topology_passes_above_the_flow_cap() -> None:
    art = parse_artifacts(str(FIXTURES / "topology-pass.drawio"))[0]
    assert art.diagram_class == "topology"
    assert 12 < len(art.node_names) <= TOPOLOGY_NODE_CAP
    assert _blocking("topology-pass") == []
    assert "unknown-diagram-class" not in _findings("topology-pass")
    assert "orphan-landscape" not in _findings("topology-pass")


def test_same_figure_as_flow_is_over_the_cap() -> None:
    assert _blocking("topology-as-flow") == ["node-count"]


def test_topology_over_its_cap_is_an_error() -> None:
    f = _findings("topology-fail-cap")
    assert f["node-count"]["severity"] == "ERROR"


def test_comparison_passes_with_two_panels() -> None:
    assert _blocking("comparison-pass") == []
    f = _findings("comparison-pass")
    assert "panel-node-count" not in f
    assert "graph-islands" not in f


def test_comparison_panel_over_cap_is_a_warning() -> None:
    f = _findings("comparison-fail-panel")
    hit = f["panel-node-count"]
    assert hit["severity"] == "WARNING"
    assert f"=13>{COMPARISON_PANEL_NODE_CAP}" in hit["reason"]
    assert "node-count" not in f


def test_comparison_with_one_panel_is_reported() -> None:
    assert _findings("comparison-single-panel")["panel-node-count"]["reason"] == "panels-missing:1"


def test_panel_rule_is_inert_on_other_classes() -> None:
    art = parse_artifacts(str(FIXTURES / "topology-pass.drawio"))[0]
    assert "panel-node-count" not in {f["rule"] for f in lint(art)["findings"]}


def test_comparison_does_not_judge_left_of_diagram_body(monkeypatch) -> None:
    from rule_engine import geometry as geo

    monkeypatch.setattr(
        geo, "check_legend_placement", lambda _g: [("legend", "left-of-diagram-body")]
    )
    comp = parse_artifacts(str(FIXTURES / "comparison-pass.drawio"))[0]
    flow = parse_artifacts(str(FIXTURES / "topology-as-flow.drawio"))[0]
    assert "legend-placement" not in {f["rule"] for f in lint(comp)["findings"]}
    assert "legend-placement" in {f["rule"] for f in lint(flow)["findings"]}


def test_node_count_thresholds_per_class() -> None:
    art = parse_artifacts(str(FIXTURES / "topology-pass.drawio"))[0]
    names = ["n"] * 31
    base = {"node_names": names}
    import dataclasses

    comp = dataclasses.replace(art, diagram_class="comparison", **base)
    assert linter._check_node_count(comp) == linter.Severity.WARNING
    comp = dataclasses.replace(art, diagram_class="comparison", node_names=["n"] * 51)
    assert linter._check_node_count(comp) == linter.Severity.ERROR
    comp = dataclasses.replace(art, diagram_class="comparison", node_names=["n"] * 30)
    assert linter._check_node_count(comp) is False


@given(
    k=st.integers(min_value=0, max_value=40),
    stray=st.integers(min_value=0, max_value=5),
)
def test_panel_counts_property(k: int, stray: int) -> None:
    """Every node is counted at most once; nodes outside the panel are not counted."""
    inside = {f"n{i}": (20.0 + 10 * i, 20.0, 10.0, 10.0) for i in range(k)}
    outside = {f"s{i}": (5000.0 + 10 * i, 20.0, 10.0, 10.0) for i in range(stray)}
    box = {"panel": (0.0, 0.0, 1000.0, 100.0), "inner": (10.0, 10.0, 900.0, 60.0)}
    counts = panel_node_counts({**inside, **outside}, box)
    assert counts == [("panel", k)]
    assert bool(over_cap_panels(counts)) == (k > COMPARISON_PANEL_NODE_CAP)
