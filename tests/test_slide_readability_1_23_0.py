"""Slide-scale readability lint (1.23.0 PR A4): parallel-edge-min-gap,
marker-overlaps-edge-label, badge-over-arrowhead."""

from __future__ import annotations

import random
import shutil
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.cli import parse_artifacts
from rule_engine.geometry import Box, DiagramGeometry, EdgeGeom
from rule_engine.geometry.slide_readability import (
    badge_over_arrowhead,
    marker_label_overlaps,
    parallel_edge_gaps,
)
from rule_engine.linter import lint

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "slide"
RULES = ("parallel-edge-min-gap", "marker-overlaps-edge-label", "badge-over-arrowhead")
CASES = (
    ("readability-parallel", "parallel-edge-min-gap"),
    ("readability-marker", "marker-overlaps-edge-label"),
    ("readability-badge", "badge-over-arrowhead"),
)


def _found(path: Path) -> dict[str, dict]:
    art = parse_artifacts(str(path))[0]
    return {f["rule"]: f for f in lint(art)["findings"] if f["rule"] in RULES}


@pytest.mark.parametrize(("stem", "rule"), CASES)
def test_fail_fixture_trips_only_its_rule_as_warning(stem, rule):
    found = _found(FIXTURES / f"{stem}-fail.drawio")
    assert list(found) == [rule]
    assert found[rule]["severity"] == "WARNING"


@pytest.mark.parametrize(("stem", "rule"), CASES)
def test_pass_fixture_is_clean(stem, rule):
    assert _found(FIXTURES / f"{stem}-pass.drawio") == {}


@pytest.mark.parametrize(("stem", "rule"), CASES)
@pytest.mark.parametrize(
    ("cls", "expect"), [("flow", False), ("landscape", False), ("topology", True)]
)
def test_rules_are_gated_to_slide_and_topology(tmp_path, stem, rule, cls, expect):
    shutil.copy(FIXTURES / f"{stem}-fail.drawio", tmp_path / "x.drawio")
    (tmp_path / "x.diagram.md").write_text(f"---\ndiagram_class: {cls}\n---\n# x\n")
    assert (rule in _found(tmp_path / "x.drawio")) is expect


def test_parallel_reason_names_pair_count_and_limit():
    reason = _found(FIXTURES / "readability-parallel-fail.drawio")["parallel-edge-min-gap"][
        "reason"
    ]
    # 10 pt at 5 in over a ~1.0k px model is 28 px; the closest pair is 22 px.
    assert reason == "parallel-edge-min-gap:1:min-22px<29px"


# ------------------------------------------------------------------ properties

_BOX = {n: Box(n, x, y, 78.0, 78.0) for n, x, y in (("a", 60, 100), ("b", 460, 100))}
_BOX |= {n: Box(n, x, y, 78.0, 78.0) for n, x, y in (("c", 60, 260), ("d", 460, 190))}


def _edge(eid, src, tgt, pts=()):
    return EdgeGeom(eid, src, tgt, True, (1.0, 0.5), (0.0, 0.5), points=list(pts))


def _geo(gap_y: float, disc: tuple[float, float], badge: tuple[float, float]) -> DiagramGeometry:
    geo = DiagramGeometry()
    geo.nodes.update(_BOX)
    e1 = _edge("e1", "a", "b")
    e1.label = "calls"
    geo.edges += [
        e1,
        _edge("e2", "c", "d", [(150, 299), (150, gap_y), (440, gap_y), (440, 229)]),
    ]
    geo.decorations["nodemarker-a-0"] = Box("nodemarker-a-0", *disc, 24.0, 24.0)
    geo.decorations["rolebadge-b"] = Box("rolebadge-b", *badge, 22.0, 18.0)
    return geo


def _all(geo: DiagramGeometry):
    return (parallel_edge_gaps(geo), marker_label_overlaps(geo), badge_over_arrowhead(geo))


_geos = st.builds(
    _geo,
    st.integers(100, 230).map(float),
    st.tuples(st.integers(250, 340).map(float), st.integers(100, 170).map(float)),
    st.tuples(st.integers(400, 540).map(float), st.integers(90, 160).map(float)),
)


@settings(deadline=None, max_examples=60)
@given(_geos, st.integers(0, 10_000))
def test_result_is_independent_of_edge_and_decoration_order(geo, seed):
    want = _all(geo)
    rng = random.Random(seed)
    rng.shuffle(geo.edges)
    items = list(geo.decorations.items())
    rng.shuffle(items)
    geo.decorations = dict(items)
    assert _all(geo) == want


@settings(deadline=None, max_examples=60)
@given(_geos)
def test_checks_are_repeatable(geo):
    assert _all(geo) == _all(geo)


@settings(deadline=None, max_examples=60)
@given(_geos, st.integers(900, 2000), st.integers(900, 2000))
def test_an_unrelated_distant_node_changes_nothing(geo, x, y):
    want = _all(geo)
    geo.nodes["z"] = Box("z", float(x), float(y), 78.0, 78.0)
    assert _all(geo) == want


@settings(deadline=None, max_examples=60)
@given(st.integers(100, 230))
def test_parallel_gap_is_reported_exactly_inside_the_window(gap_y):
    # e1 runs at y=139; the e2 leg at gap_y is |gap_y - 139| px away.
    geo = _geo(float(gap_y), (0.0, 0.0), (0.0, 0.0))
    gap = abs(gap_y - 139)
    hit = bool(parallel_edge_gaps(geo, 29.0))
    assert hit is (20 <= gap < 29)
