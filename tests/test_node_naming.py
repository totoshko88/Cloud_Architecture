"""``node-naming``: duplicate labels and mixed casing styles."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import naming
from rule_engine.linter import Artifact, lint


@pytest.mark.parametrize(
    ("label", "style"),
    [
        ("api-gateway", naming.STYLE_KEBAB),
        ("gemini-agent-\nplatform", naming.STYLE_KEBAB),
        ("task_queue", naming.STYLE_SNAKE),
        ("taskQueue", naming.STYLE_CAMEL),
        ("API Gateway", naming.STYLE_TITLE),
        ("Amazon Quick", naming.STYLE_TITLE),
        ("end user", naming.STYLE_LOWER),
        ("Lambda", None),
        ("RDS", None),
        ("lb", None),
        ("", None),
        ("1 2", None),
    ],
)
def test_casing_style(label, style):
    assert naming.casing_style(label) == style


def test_duplicates_same_parent_only():
    nodes = [
        ("a", "RDS", "p1"),
        ("b", "rds", "p1"),
        ("c", "RDS", "p2"),
        ("d", "RDS-standby", "p3"),
        ("e", "RDS", "p3"),
    ]
    assert naming.duplicate_labels(nodes) == [("rds", ["a", "b"]), ("rds", ["d", "e"])]


def test_mixed_casing_reports_minority_and_ties_are_deterministic():
    nodes = [
        ("a", "api-gateway", "1"),
        ("b", "task-queue", "1"),
        ("c", "Amazon Quick", "1"),
        ("d", "Lambda", "1"),
    ]
    assert naming.mixed_casing(nodes) == (naming.STYLE_KEBAB, ["c"])
    tie = [("a", "api-gateway", "1"), ("b", "Amazon Quick", "1")]
    assert naming.mixed_casing(tie) == (naming.STYLE_TITLE, ["a"])  # ties: style name sorts first
    assert naming.mixed_casing([("a", "api-gateway", "1"), ("b", "Lambda", "1")]) is None


def _rule(nodes):
    art = Artifact(kind="diagram", is_drawio=True, node_cells=nodes)
    return [f for f in lint(art)["findings"] if f["rule"] == "node-naming"]


def test_rule_reports_duplicates_and_mixed_casing_as_warnings():
    f = _rule(
        [
            ("a", "App", "p"),
            ("b", "App", "p"),
            ("c", "task-queue", "p"),
            ("d", "job-queue", "p"),
            ("e", "End User", "p"),
        ]
    )
    by_reason = {x["reason"].split(":")[0]: x for x in f}
    assert by_reason["duplicate-labels"]["offenders"] == ["a", "b"]
    assert by_reason["mixed-casing"]["offenders"] == [
        "e"
    ]  # "App" has no style; kebab x2 beats "End User"
    assert all(x["severity"] == "WARNING" for x in f)


def test_clean_and_unparsed_artifacts_raise_nothing():
    assert not _rule([("a", "Lambda", "p"), ("b", "RDS", "p"), ("c", "API Gateway", "p")])
    assert not _rule(None)
    assert not _rule([])


@given(st.lists(st.tuples(st.text("abc -_", max_size=8), st.sampled_from(["p", "q"])), max_size=8))
def test_results_are_sorted_and_order_independent(items):
    nodes = [(f"n{i}", label, parent) for i, (label, parent) in enumerate(items)]
    assert naming.duplicate_labels(nodes) == naming.duplicate_labels(list(reversed(nodes)))
    a, b = naming.mixed_casing(nodes), naming.mixed_casing(list(reversed(nodes)))
    assert a == b
    if a:
        assert a[1] == sorted(a[1])
