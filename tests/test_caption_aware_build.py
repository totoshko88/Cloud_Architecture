"""Opt-in ``build_diagram(caption_aware=True)`` with its lint rollback guard.

The build moves an unpinned bottom drop from a captioned source to the source's
right face, lints the plain and the moved document, and keeps the moved one only
when it is strictly better (``diagram_layout._aware_is_better``); otherwise it
returns the plain build. The default is byte-identical.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine import diagram_layout as dl
from rule_engine import geometry as geo
from rule_engine.diagram_layout import Edge, Node, build_diagram, builtin_icon
from rule_engine.drawio_model import parse_drawio
from tests.hypermark_fixtures import lint_findings

_ICON = builtin_icon("shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;")
_TITLE = "aws probe — 111111111111 / us-east-1 | 2026-12-17 | v1"


def _own_label_cuts(findings: list[dict[str, object]]) -> int:
    return sum(
        1
        for f in findings
        if f["rule"] == "edge-crosses-label" and f["reason"] == "edge-crosses-own-label"
    )


def _blocking(findings: list[dict[str, object]]) -> list[tuple[object, object]]:
    return sorted(
        (f["rule"], f["reason"])
        for f in findings
        if f["severity"] in ("ERROR", "CRITICAL") and f["rule"] != "companion-doc"
    )


def _violations(text: str) -> tuple[int, int]:
    errors, warnings = geo.rule_violations(
        geo.build_geometry(parse_drawio(text, path="<t>.drawio")[0])
    )
    return len(errors), len(warnings)


# --- build side ----------------------------------------------------------


def _stack(**kw: object) -> str:
    nodes = [
        Node(id="api-gateway-front", label="api-gateway-front", x=200, y=200, render=_ICON),
        Node(id="worker", label="worker", x=200, y=400, render=_ICON),
        Node(id="queue", label="queue", x=500, y=200, render=_ICON),
    ]
    edges = [
        Edge(id="e1", source="api-gateway-front", target="queue", marker="1"),
        Edge(
            id="e2",
            source="api-gateway-front",
            target="worker",
            marker="2",
            exit=(0.5, 1.0),
            entry=(0.5, 0.0),
        ),
    ]
    return build_diagram(
        diagram_id="p",
        diagram_name="p",
        title=_TITLE,
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. a (HTTPS)", "2. b (HTTPS)"],
        legend_x=800,
        **kw,
    )


def test_build_side_removes_the_cut_the_post_pass_leaves(tmp_path: Path) -> None:
    plain = _stack(caption_safe=False)
    aware = _stack(caption_safe=False, caption_aware=True)
    before = lint_findings(tmp_path, plain, "01-plain.drawio")
    after = lint_findings(tmp_path, aware, "01-aware.drawio")
    assert _own_label_cuts(before) == 1
    assert _own_label_cuts(after) == 0
    assert _blocking(after) == []
    assert _violations(aware)[0] <= _violations(plain)[0]


def test_build_side_off_is_byte_identical() -> None:
    assert _stack(caption_aware=False) == _stack()


def test_build_side_keeps_a_pinned_drop() -> None:
    pts = ((239.0, 360.0),)
    nodes = [
        Node(id="a-long-source-name", label="a-long-source-name", x=200, y=200, render=_ICON),
        Node(id="b", label="b", x=200, y=400, render=_ICON),
    ]
    edges = [
        Edge(
            id="e1",
            source=nodes[0].id,
            target="b",
            marker="1",
            exit=(0.5, 1.0),
            entry=(0.5, 0.0),
            points=pts,
        )
    ]
    assert dl._caption_aware_edges(edges, nodes, frozenset({"e1"})) is None
    assert dl._caption_aware_edges(edges, nodes, frozenset()) is not None


def test_build_side_keeps_a_crowded_face() -> None:
    nodes = [Node(id="s", label="source", x=200, y=200, render=_ICON)]
    nodes += [Node(id=f"t{i}", label=f"t{i}", x=500, y=100 * i, render=_ICON) for i in range(2)]
    nodes.append(Node(id="d", label="d", x=200, y=400, render=_ICON))
    edges = [Edge(id=f"r{i}", source="s", target=f"t{i}", marker=str(i + 1)) for i in range(2)]
    edges.append(
        Edge(id="down", source="s", target="d", marker="3", exit=(0.5, 1.0), entry=(0.5, 0.0))
    )
    assert dl._caption_aware_edges(edges, nodes, frozenset()) is None


# --- rollback guard (1.26.0) ----------------------------------------------


def _profile(counts: dict[str, int], blocking: frozenset[str] = frozenset()):
    return counts, blocking


def test_guard_keeps_aware_when_lint_is_not_worse() -> None:
    plain = _stack(caption_safe=False)
    aware = _stack(caption_safe=False, caption_aware=True)
    assert aware != plain
    assert _stack(caption_safe=False, caption_aware=True) == aware


@pytest.mark.parametrize(
    ("after", "before"),
    [
        (_profile({"edge-bends": 1}), _profile({})),  # a WARNING rule base lacks
        (_profile({}, frozenset({"edge-routing"})), _profile({})),  # a new ERROR
        (_profile({"collinear-edges": 3}), _profile({"collinear-edges": 2})),  # count up
        (_profile({"detour-hook": 1}), _profile({})),
        (_profile({"edge-on-container-border": 5}), _profile({"edge-on-container-border": 4})),
        (None, _profile({})),  # unparsable
    ],
)
def test_guard_rolls_back_on_worse_lint(monkeypatch, after, before) -> None:
    plain = _stack(caption_safe=False)
    aware_text = _stack(caption_safe=False, caption_aware=True)
    monkeypatch.setattr(dl, "_lint_profile", lambda t: after if t == aware_text else before)
    assert dl._aware_is_better(aware_text, plain) is False


def test_guard_accepts_equal_or_lower_counts(monkeypatch) -> None:
    plain = _stack(caption_safe=False)
    aware_text = _stack(caption_safe=False, caption_aware=True)
    low, high = _profile({"collinear-edges": 1}), _profile({"collinear-edges": 2, "edge-label": 1})
    monkeypatch.setattr(dl, "_lint_profile", lambda t: low if t == aware_text else high)
    assert dl._aware_is_better(aware_text, plain) is True


def test_build_rolls_back_to_the_default_build(monkeypatch) -> None:
    plain = _stack(caption_safe=False)
    aware_text = _stack(caption_safe=False, caption_aware=True)
    assert aware_text != plain
    worse = _profile({"collinear-edges": 9})
    monkeypatch.setattr(dl, "_lint_profile", lambda t: worse if t != plain else _profile({}))
    assert _stack(caption_safe=False, caption_aware=True) == plain


# --- properties -----------------------------------------------------------


def _random_stack(dx: int, dy: int, label: str, **kw: object) -> str:
    nodes = [
        Node(id="src", label=label, x=200, y=200, render=_ICON),
        Node(id="below", label="below", x=200 + dx, y=200 + dy, render=_ICON),
        Node(id="side", label="side", x=520, y=200, render=_ICON),
    ]
    edges = [
        Edge(id="e1", source="src", target="side", marker="1"),
        Edge(id="e2", source="src", target="below", marker="2", exit=(0.5, 1.0), entry=(0.5, 0.0)),
    ]
    return build_diagram(
        diagram_id="p",
        diagram_name="p",
        title=_TITLE,
        boundaries=[],
        nodes=nodes,
        edges=edges,
        flow_lines=["Flow", "1. a (HTTPS)", "2. b (HTTPS)"],
        legend_x=800,
        caption_safe=False,
        **kw,
    )


@settings(max_examples=6, deadline=None)
@given(
    dx=st.sampled_from((0, 60, 140)),
    dy=st.sampled_from((200, 260, 340)),
    label=st.sampled_from(("api", "api-gateway-front", "a-much-longer-source-name")),
)
def test_aware_build_is_plain_or_strictly_better_and_deterministic(dx, dy, label) -> None:
    plain = _random_stack(dx, dy, label)
    aware = _random_stack(dx, dy, label, caption_aware=True)
    assert aware == _random_stack(dx, dy, label, caption_aware=True)
    if aware != plain:
        assert dl._aware_is_better(aware, plain)
        assert _violations(aware)[0] <= _violations(plain)[0]
