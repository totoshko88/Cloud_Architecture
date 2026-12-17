"""Properties of ``multi-az-service-duplicated`` and ``implausible-flow`` (1.23.0 PR B2).

Findings do not depend on node order, an unrelated node adds nothing to the others, and
linting twice gives identical findings.
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.cli import parse_artifacts
from rule_engine.linter import RULE_IMPLAUSIBLE_FLOW, RULE_MULTI_AZ_SERVICE_DUPLICATED, lint
from tests.test_semantics_b2_1_23_0 import build

RULES = (RULE_MULTI_AZ_SERVICE_DUPLICATED, RULE_IMPLAUSIBLE_FLOW)
CAPTIONS = ["ALB az1", "ALB az2", "NLB", "RDS", "Assets", "Route 53", "CloudFormation", "x"]
ROLES = ["lb", "managed_sql", "object_store", "dns", "nat_gateway", "ec2_instance", "application"]
FRAMES = [
    ("vpc", "network_boundary", 40, 60, 900, 1300),
    ("az1", "availability_domain", 60, 100, 400, 1240),
    ("az2", "availability_domain", 500, 100, 400, 1240),
]
X = {0: 100, 1: 540, 2: 960}  # az1, az2, outside every AZ frame

nodes_st = st.lists(
    st.tuples(st.sampled_from(CAPTIONS), st.sampled_from(ROLES), st.integers(0, 2)),
    min_size=1,
    max_size=7,
)
edges_st = st.lists(
    st.tuples(st.integers(0, 6), st.integers(0, 6), st.sampled_from(["1", "routes", "x"])),
    max_size=6,
)


def _rows(nodes):
    return [(f"n{i}", c, r, X[z], 120 + 110 * i) for i, (c, r, z) in enumerate(nodes)]


def _edges(rows, edges):
    n = len(rows)
    return [(f"e{k}", rows[a % n][0], rows[b % n][0], lab) for k, (a, b, lab) in enumerate(edges)]


def _findings(tmp_path: Path, rows, edges) -> dict[str, set[str]]:
    path = tmp_path / "d.drawio"
    path.write_text(build(rows, FRAMES, edges), encoding="utf-8")
    (art,) = parse_artifacts(str(path))
    out: dict[str, set[str]] = {}
    for f in lint(art)["findings"]:
        if f["rule"] in RULES:
            out.setdefault(f["rule"], set()).update(f["reason"].split(";"))
    return out


@given(nodes_st, edges_st, st.randoms(use_true_random=False))
def test_findings_do_not_depend_on_node_order(tmp_path, nodes, edges, rnd) -> None:
    rows = _rows(nodes)
    ed = _edges(rows, edges)
    shuffled = list(rows)
    rnd.shuffle(shuffled)
    assert _findings(tmp_path, rows, ed) == _findings(tmp_path, shuffled, ed)


@given(nodes_st, edges_st)
def test_an_unrelated_node_adds_nothing_elsewhere(tmp_path, nodes, edges) -> None:
    rows = _rows(nodes)
    ed = _edges(rows, edges)
    before = _findings(tmp_path, rows, ed)
    extra = [*rows, ("extra", "Orders API", "application", 960, 1300)]
    assert _findings(tmp_path, extra, ed) == before


@given(nodes_st, edges_st)
def test_lint_twice_is_identical(tmp_path, nodes, edges) -> None:
    rows = _rows(nodes)
    path = tmp_path / "d.drawio"
    path.write_text(build(rows, FRAMES, _edges(rows, edges)), encoding="utf-8")
    (art,) = parse_artifacts(str(path))
    assert lint(art) == lint(art)
