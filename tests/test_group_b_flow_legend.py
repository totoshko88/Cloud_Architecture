"""1.19.0 feedback group B: flow-legend ranges, edge-protocol markers, diagnostics.

FB-04: one Flow line may cover several markers (``3-5.`` / ``3, 5.``).
FB-15: ``edge-protocol`` reads the Flow step(s) of a numbered marker, also a
listed marker (``7, 8``) and a Flow line that covers a range.
FB-29: ``title-versioned`` and ``overlay-legend-coverage`` say what is wrong.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rule_engine import edge_metrics
from rule_engine.edge_metrics import flow_step_numbers
from rule_engine.geometry import Box, DiagramGeometry, EdgeGeom
from rule_engine.linter import Artifact, Edge, lint

# --- FB-04 ------------------------------------------------------------------


def test_single_number_forms_are_unchanged():
    assert flow_step_numbers("3. Users call the API") == [3]
    assert flow_step_numbers("  12) text") == [12]
    assert flow_step_numbers("Flow") == []
    assert flow_step_numbers("3 text without a dot") == []


def test_range_and_list_forms():
    assert flow_step_numbers("3-5. a") == [3, 4, 5]
    assert flow_step_numbers("3 - 5) a") == [3, 4, 5]
    assert flow_step_numbers("3\u20135. a") == [3, 4, 5]
    assert flow_step_numbers("3, 5. a") == [3, 5]
    assert flow_step_numbers("7,3,5. a") == [3, 5, 7]


def test_reversed_or_huge_range_covers_nothing_as_before():
    assert flow_step_numbers("5-3. a") == []
    assert flow_step_numbers("1-99999999. a") == []


@given(lo=st.integers(0, 500), span=st.integers(0, 150))
def test_range_expands_to_every_covered_number(lo, span):
    hi = lo + span
    assert flow_step_numbers(f"{lo}-{hi}. step") == list(range(lo, hi + 1))


@given(nums=st.sets(st.integers(0, 999), min_size=2, max_size=8))
def test_list_expands_to_exactly_its_members(nums):
    order = sorted(nums, reverse=True)
    assert flow_step_numbers(", ".join(map(str, order)) + ". step") == sorted(nums)


@given(n=st.integers(0, 10_000), tail=st.text(alphabet="abc xyz", max_size=12))
def test_plain_number_is_exactly_the_old_behaviour(n, tail):
    assert flow_step_numbers(f"{n}. {tail}") == [n]


def _art(labels, flow_lines):
    return Artifact(
        kind="diagram",
        node_names=["a", "b", "c", "d"],
        edges=[Edge(source="a", target="b", label=lb) for lb in labels],
        has_legend=True,
        icons=[{"resolved": True, "style": "shape=mxgraph.aws4.resourceIcon"}],
        title_cell="aws payments — 123456789012 / us-east-1 | 2025-01-15 | v1",
        source_format="plantuml",
        diagram_type="c4",
        is_drawio=True,
        has_companion_doc=True,
        flow_legend_lines=flow_lines,
    )


def _rules(result):
    return {f["rule"] for f in result["findings"]}


def _finding(result, rule):
    return next(f for f in result["findings"] if f["rule"] == rule)


def test_flow_legend_range_line_covers_every_marker():
    flow = ["Flow", "1-3. request path", "4, 5. replies"]
    assert "flow-legend" not in _rules(lint(_art(["1", "2", "3", "4", "5"], flow)))


def test_flow_legend_still_reports_a_marker_no_line_covers():
    flow = ["Flow", "1-3. request path"]
    f = _finding(lint(_art(["1", "2", "3", "4"], flow)), "flow-legend")
    assert f["offenders"] == ["marker-4"]


# --- FB-15 ------------------------------------------------------------------


def _proto_geo(label):
    g = DiagramGeometry()
    g.nodes["a"] = Box("a", 0, 0, 78, 78)
    g.nodes["b"] = Box("b", 500, 0, 78, 78)
    g.containers["c"] = Box("c", 400, -50, 300, 300)
    g.edges.append(
        EdgeGeom(
            id="e1",
            source="a",
            target="b",
            orthogonal=True,
            exit=(1.0, 0.5),
            entry=(0.0, 0.5),
            label=label,
        )
    )
    return g


def test_edge_protocol_single_marker_unchanged():
    flow = ["Flow", "1. Client calls over HTTPS"]
    assert edge_metrics.missing_protocol(_proto_geo("1"), flow) == []
    assert edge_metrics.missing_protocol(_proto_geo("2"), flow) == ["e1"]


def test_edge_protocol_unnumbered_label_unchanged():
    flow = ["Flow", "1. Client calls over HTTPS"]
    assert edge_metrics.missing_protocol(_proto_geo("reads"), flow) == ["e1"]
    assert edge_metrics.missing_protocol(_proto_geo("reads over TLS"), flow) == []


def test_edge_protocol_reads_range_flow_line_and_listed_marker():
    flow = ["Flow", "1-3. SQL over TLS", "4. Plain copy"]
    assert edge_metrics.missing_protocol(_proto_geo("2"), flow) == []
    assert edge_metrics.missing_protocol(_proto_geo("3"), flow) == []
    assert edge_metrics.missing_protocol(_proto_geo("1, 2"), flow) == []
    assert edge_metrics.missing_protocol(_proto_geo("4"), flow) == ["e1"]
    assert edge_metrics.missing_protocol(_proto_geo("4, 2"), flow) == []


# --- FB-29 ------------------------------------------------------------------


def test_title_versioned_reason_says_what_is_missing():
    none = _art([], None)
    none.title_cell = None
    f = _finding(lint(none), "title-versioned")
    assert f["offenders"] == []
    assert f["reason"].startswith("no-title-cell-matches-format")
    partial = _art([], None)
    partial.title_cell = "aws payments — acct / region | v1"
    assert _finding(lint(partial), "title-versioned")["reason"] == "title-missing-date"
    partial.title_cell = "aws payments — acct / region | 2025-01-15"
    assert _finding(lint(partial), "title-versioned")["reason"] == "title-missing-version"


def test_overlay_legend_coverage_reason_names_the_missing_tokens():
    art = _art([], None)
    art.overlay_markers = ["standby", "supporting", "unconfirmed"]
    art.legend_overlay_terms = ["standby"]
    f = _finding(lint(art), "overlay-legend-coverage")
    assert f["offenders"] == ["supporting", "unconfirmed"]
    assert f["reason"] == "undocumented-overlay:supporting,unconfirmed"
