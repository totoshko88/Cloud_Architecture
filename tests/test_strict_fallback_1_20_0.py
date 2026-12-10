"""FB-FDE-1: a strict layout whose scored result is clean must not raise just
because the legacy cost-guard finish fails (retry-only fallback, 1.20.0)."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine.layout import pipeline
from rule_engine.layout.model import DiagramSpec, EdgeSpec, NodeSpec
from rule_engine.layout.repair import LayoutError
from tests.test_layout_engine_property import _small_valid_spec


def _spec() -> DiagramSpec:
    nodes = (
        NodeSpec("a", "fn", "actors", "", 0),
        NodeSpec("b", "fn", "workers", "", 0),
        NodeSpec("c", "obj", "data", "", 0),
    )
    edges = (EdgeSpec("e1", "a", "b", "1"), EdgeSpec("e2", "b", "c", "2"))
    flow = ("Flow", "1. a to b", "2. b to c")
    return DiagramSpec("fb1", "fb1", "north-south", nodes, edges, (), flow, "fb1")


def _geometry(placed):
    return (
        {k: (b.x, b.y, b.w, b.h) for k, b in sorted(placed.nodes.items())},
        [(pe.spec.id, pe.points, pe.exit, pe.entry) for pe in placed.edges],
        placed.layout_warnings,
    )


def _fail_legacy_guard_in_strict(monkeypatch):
    """Reproduce the disagreement: the scored finish is clean, only the legacy
    finish (the Property 4 cost guard) fails its strict oracle."""
    legacy_ids: set[int] = set()
    real_route = pipeline._place_and_route
    real_finish = pipeline._finish

    def route(spec):
        out = real_route(spec)
        legacy_ids.add(id(out))
        return out

    def finish(spec, candidate, *, strict=True):
        if strict and id(candidate) in legacy_ids:
            raise LayoutError("corridor-sharing on ('e2', 'e1') after 8 repair passes")
        return real_finish(spec, candidate, strict=strict)

    monkeypatch.setattr(pipeline, "_place_and_route", route)
    monkeypatch.setattr(pipeline, "_finish", finish)


def test_strict_accepts_clean_scored_when_only_legacy_guard_fails(monkeypatch):
    spec = _spec()
    clean = pipeline.layout(spec)
    assert clean.layout_warnings == ()
    _fail_legacy_guard_in_strict(monkeypatch)
    placed = pipeline.layout(spec, strict=True)
    assert placed.layout_warnings == ()
    assert placed.degraded is False
    assert _geometry(placed) == _geometry(clean)


def test_strict_still_raises_when_the_retry_has_warnings(monkeypatch):
    from rule_engine.layout.repair import OracleFindings

    stuck = OracleFindings(blocking=[("node-overlap", ("a", "b"))], fixable=[])
    monkeypatch.setattr(pipeline, "_run_oracle", lambda cand, **_kw: stuck)
    with pytest.raises(LayoutError):
        pipeline.layout(_spec(), strict=True)
    with pytest.raises(LayoutError):
        pipeline.layout(_spec(), legacy=True, strict=True)


def test_degraded_only_when_the_winner_has_warnings():
    placed = pipeline.layout(_spec())
    assert placed.degraded is False and placed.layout_warnings == ()


@given(_small_valid_spec())
def test_strict_equals_non_strict_when_non_strict_is_clean(spec):
    try:
        relaxed = pipeline.layout(spec)
    except Exception:  # spec the engine rejects: not this property's concern
        return
    if relaxed.layout_warnings:
        return
    strict = pipeline.layout(spec, strict=True)
    assert _geometry(strict) == _geometry(relaxed)
    assert strict.degraded is False


@given(st.just(None))
def test_strict_layout_is_deterministic(_):
    spec = _spec()
    assert _geometry(pipeline.layout(spec, strict=True)) == _geometry(
        pipeline.layout(spec, strict=True)
    )
