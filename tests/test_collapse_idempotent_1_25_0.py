"""Regression: ``collapse_collinear`` is idempotent on routes that return to a point (1.25.0)."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rule_engine import geometry as geo

# A small integer grid makes repeats, reversals and returns to the start common.
_pts = st.tuples(st.integers(0, 3), st.integers(0, 3))


def test_return_to_start_collapses_in_one_pass():
    poly = [(0, 0), (0, 1), (0, 1), (0, 0)]
    once = geo.collapse_collinear(poly)
    assert once == [(0, 0)]
    assert geo.collapse_collinear(once) == once


def test_backtrack_to_a_prior_point_keeps_the_rest():
    assert geo.collapse_collinear([(5, 5), (0, 0), (0, 3), (0, 0)]) == [(5, 5), (0, 0)]


@given(poly=st.lists(_pts, min_size=0, max_size=12))
def test_collapse_is_idempotent_with_repeats_and_reversals(poly):
    once = geo.collapse_collinear(poly)
    assert geo.collapse_collinear(once) == once
    for a, b in zip(once, once[1:]):
        assert a != b
    for a, b, c in zip(once, once[1:], once[2:]):
        assert not (a[0] == b[0] == c[0]) and not (a[1] == b[1] == c[1])
