"""1.26.0 ``DiagramSpec.band_group_columns``: opt-in side-by-side columns of
south-band groups. The default (1) is byte-identical. No icon assets needed."""

from __future__ import annotations

import itertools
from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.layout import layout
from rule_engine.layout.base import SpecError, _split_columns
from tests.band_fixtures import band_spec


def _groups(shape):
    """``shape``: one list per group of row sizes -> ``band_spec`` group decls."""
    groups, row, n = [], 0, 0
    for gi, rows in enumerate(shape):
        decl = []
        for size in rows:
            decl.append((row, tuple(f"n{n + k}" for k in range(size))))
            n += size
            row += 1
        groups.append((f"Group {gi}", decl))
    return groups


def _spec(shape, **kw):
    return band_spec(_groups(shape), **kw)


def _members(spec, gi):
    return set(spec.band_groups[gi][1])


def _boxes(placed, ids):
    return [placed.nodes[i] for i in ids]


def test_default_is_one_column_and_inert():
    spec = _spec([[2], [3], [2, 1]])
    assert spec.band_group_columns == 1
    a = layout(spec, strict=False)
    b = layout(replace(spec, band_group_columns=1), strict=False)
    assert {k: (v.x, v.y) for k, v in a.nodes.items()} == {
        k: (v.x, v.y) for k, v in b.nodes.items()
    }


def test_two_columns_is_wider_and_shorter():
    spec = _spec([[3], [3], [3], [3]])
    one = layout(spec, strict=False)
    two = layout(replace(spec, band_group_columns=2), strict=False)
    ids = [n.id for n in spec.nodes if n.id != "vpce"]
    h1 = max(b.y for b in _boxes(one, ids)) - min(b.y for b in _boxes(one, ids))
    h2 = max(b.y for b in _boxes(two, ids)) - min(b.y for b in _boxes(two, ids))
    w1 = max(b.x for b in _boxes(one, ids)) - min(b.x for b in _boxes(one, ids))
    w2 = max(b.x for b in _boxes(two, ids)) - min(b.x for b in _boxes(two, ids))
    assert h2 < h1 and w2 > w1


def test_reading_order_column_one_then_two():
    spec = replace(_spec([[2], [2], [2], [2]]), band_group_columns=2)
    placed = layout(spec, strict=False)
    left = [max(b.x for b in _boxes(placed, _members(spec, g))) for g in (0, 1)]
    right = [min(b.x for b in _boxes(placed, _members(spec, g))) for g in (2, 3)]
    assert max(left) < min(right)


def test_a_group_stays_in_one_column():
    spec = replace(_spec([[2, 2], [3], [1, 2]]), band_group_columns=2)
    placed = layout(spec, strict=False)
    for gi in range(3):
        xs = [b.x for b in _boxes(placed, _members(spec, gi))]
        assert max(xs) - min(xs) <= 3 * 220


@pytest.mark.parametrize("bad", [0, 5, -1, True, 2.0])
def test_bad_value_raises(bad):
    with pytest.raises(SpecError):
        layout(replace(_spec([[1], [1]]), band_group_columns=bad), strict=False)


def test_single_group_with_two_columns_is_unchanged():
    spec = _spec([[3]])
    a = layout(spec, strict=False)
    b = layout(replace(spec, band_group_columns=2), strict=False)
    assert {k: (v.x, v.y) for k, v in a.nodes.items()} == {
        k: (v.x, v.y) for k, v in b.nodes.items()
    }


# --- _split_columns: pure properties ----------------------------------------


def _brute(heights, k):
    n = len(heights)
    best = None
    for cuts in itertools.chain.from_iterable(
        itertools.combinations(range(1, n), c) for c in range(0, min(k, n))
    ):
        bounds = (0, *cuts, n)
        m = max(sum(heights[a:b]) for a, b in zip(bounds, bounds[1:]))
        best = m if best is None else min(best, m)
    return best


@given(st.lists(st.integers(1, 6), min_size=1, max_size=9), st.integers(1, 4))
def test_split_is_contiguous_optimal_and_deterministic(heights, k):
    parts = _split_columns(heights, k)
    assert parts == _split_columns(heights, k)
    assert parts[0][0] == 0 and parts[-1][1] == len(heights)
    assert all(a[1] == b[0] and a[0] < a[1] for a, b in zip(parts, parts[1:]))
    assert len(parts) <= k
    assert max(sum(heights[lo:hi]) for lo, hi in parts) == _brute(heights, k)


# --- layout properties --------------------------------------------------------

_shape = st.lists(st.lists(st.integers(1, 4), min_size=1, max_size=2), min_size=1, max_size=6)


@settings(max_examples=15, deadline=None)
@given(_shape, st.integers(1, 3))
def test_columns_never_overlap_nodes_and_never_get_taller(shape, k):
    spec = _spec(shape)
    one = layout(spec, strict=False)
    many = layout(replace(spec, band_group_columns=k), strict=False)
    ids = [n.id for n in spec.nodes if n.id != "vpce"]
    boxes = _boxes(many, ids)
    for a, b in itertools.combinations(boxes, 2):
        assert a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y
    assert max(b.y for b in boxes) <= max(b.y for b in _boxes(one, ids))
    if k == 1:
        assert {i: (one.nodes[i].x, one.nodes[i].y) for i in ids} == {
            i: (many.nodes[i].x, many.nodes[i].y) for i in ids
        }


# --- neighbouring inputs that reach the same placement code -------------------


def _no_overlap(placed, ids):
    for a, b in itertools.combinations(_boxes(placed, ids), 2):
        assert a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y


def test_ungrouped_band_is_one_block_and_unchanged():
    spec = _spec([[2]], ungrouped=[(0, "u0"), (1, "u1"), (1, "u2")])
    a = layout(spec, strict=False)
    b = layout(replace(spec, band_group_columns=3), strict=False)
    ids = [n.id for n in spec.nodes if n.id != "vpce"]
    _no_overlap(b, ids)
    assert max(p.y for p in _boxes(b, ids)) <= max(p.y for p in _boxes(a, ids))


def test_caption_wrap_and_auto_order_combine_with_columns():
    spec = _spec([[2], [2], [2], [2]])
    labels = tuple((n.id, "a rather long service caption") for n in spec.nodes)
    spec = replace(spec, node_labels=labels, band_wrap="caption", band_order="auto")
    placed = layout(replace(spec, band_group_columns=2), strict=False)
    _no_overlap(placed, [n.id for n in spec.nodes if n.id != "vpce"])


def test_groups_sharing_a_band_row_do_not_overlap():
    spec = band_spec(
        [("A", [(0, ("a0", "a1"))]), ("B", [(0, ("b0", "b1"))]), ("C", [(1, ("c0",))])]
    )
    placed = layout(replace(spec, band_group_columns=2), strict=False)
    _no_overlap(placed, ["a0", "a1", "b0", "b1", "c0"])
