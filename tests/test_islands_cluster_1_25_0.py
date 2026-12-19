"""1.25.0 (FB-HM6-1): ``Node.cluster`` / ``NodeSpec.cluster``, opt-in.

A connected component whose every node declares a cluster is a deliberate
separate panel, so ``graph-islands`` is silent for it. An undeclared island still
fires at the same level, and a diagram with no cluster is unchanged. Built-in
stencils only, no icon pack needed.
"""

from __future__ import annotations

import tempfile
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine import diagram_layout as dl
from rule_engine.layout.base import SpecError
from rule_engine.layout.model import NodeSpec
from tests.test_ws5_return_flows import _build, _findings, _islands_case


def _declared(nodes, names):
    return [replace(n, cluster="ops") if n.id in names else n for n in nodes]


def _islands(tmp_path, nodes, edges):
    return _findings(tmp_path, _build(nodes, edges), "graph-islands", diagram_class="landscape")


def test_declared_cluster_is_not_an_island(tmp_path):
    nodes, edges, _ = _islands_case()
    assert _islands(tmp_path, _declared(nodes, {"c", "d"}), edges) == []


def test_default_islands_unchanged_without_cluster(tmp_path):
    nodes, edges, _ = _islands_case()
    hits = _islands(tmp_path, nodes, edges)
    assert len(hits) == 1 and hits[0]["severity"] == "WARNING"
    assert hits[0]["reason"] == "islands:2"


def test_partially_declared_component_still_fires(tmp_path):
    nodes, edges, _ = _islands_case()
    hits = _islands(tmp_path, _declared(nodes, {"c"}), edges)
    assert len(hits) == 1 and hits[0]["reason"] == "islands:2"


def test_undeclared_island_still_fires_next_to_a_declared_one(tmp_path):
    nodes, edges, _ = _islands_case()
    extra = [
        dl.Node("e", "E", 540, 120, render=nodes[0].render),
        dl.Node("f", "F", 760, 120, render=nodes[0].render),
    ]
    edges = [*edges, dl.Edge("e3", "e", "f", "3", exit=(1.0, 0.5), entry=(0.0, 0.5))]
    hits = _islands(tmp_path, _declared([*nodes, *extra], {"c", "d"}), edges)
    assert len(hits) == 1 and hits[0]["reason"] == "islands:2"
    assert sorted(hits[0]["offenders"]) in (["a", "b"], ["e", "f"])


def test_cluster_token_is_emitted_only_when_declared():
    nodes, edges, _ = _islands_case()
    assert "cluster=" not in _build(nodes, edges)
    assert "cluster=ops" in _build(_declared(nodes, {"c"}), edges)


@pytest.mark.parametrize("bad", ["", "a b", "x;y", "p=q", "ops-1"])
def test_invalid_cluster_name_is_a_spec_error(bad):
    from rule_engine.layout.base import _validate_cluster

    with pytest.raises(SpecError):
        _validate_cluster(
            NodeSpec(id="n", role="lb", lane="router", region="a", slot=0, cluster=bad)
        )


def test_valid_cluster_name_passes_and_default_is_none():
    from rule_engine.layout.base import _validate_cluster

    _validate_cluster(
        NodeSpec(id="n", role="lb", lane="router", region="a", slot=0, cluster="ops_1")
    )
    _validate_cluster(NodeSpec(id="n", role="lb", lane="router", region="a", slot=0))
    assert NodeSpec(id="n", role="lb", lane="router", region="a", slot=0).cluster is None


def _spec_with_cluster(name):
    from tests.test_label_side_1_23_0 import _spec

    spec = _spec()
    first, *rest = spec.nodes
    return replace(spec, nodes=(replace(first, cluster=name), *rest))


def test_layout_rejects_a_bad_cluster_and_keeps_a_good_one():
    from rule_engine.layout.pipeline import layout

    with pytest.raises(SpecError, match="cluster"):
        layout(_spec_with_cluster("a b"), strict=False)
    placed = layout(_spec_with_cluster("ops"), strict=False)
    assert [n.cluster for n in placed.spec.nodes][:2] == ["ops", None]


@settings(max_examples=25, deadline=None)
@given(st.sets(st.sampled_from(["a", "b", "c", "d"])))
def test_island_fires_iff_both_components_hold_an_undeclared_node(declared):
    """Components {a,b} and {c,d}: the rule fires only when both are not fully declared."""
    nodes, edges, _ = _islands_case()
    with tempfile.TemporaryDirectory() as d:
        hits = _islands(Path(d), _declared(nodes, declared), edges)
    both_open = not {"a", "b"} <= declared and not {"c", "d"} <= declared
    assert bool(hits) == both_open
