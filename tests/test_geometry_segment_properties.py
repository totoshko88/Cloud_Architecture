"""Property tests for the pure segment / box predicates in ``rule_engine.geometry``.

1.15.0 part B. Targets: :func:`segment_crosses_box` (the single obstacle
predicate every router and lint rule shares) and the small :class:`Box` helpers.

All coordinates are small integers (see ``tests.strategies``), so float
rounding never decides a verdict. The Hypothesis profile is the shared
``honest-gates`` one (``conftest.py``); no seed is fixed here.
"""

from __future__ import annotations

from hypothesis import assume, given
from hypothesis import strategies as st

from rule_engine.geometry import Box, segment_crosses_box
from tests.strategies import boxes, points

_INSET = 2.0  # segment_crosses_box's default inset


def _translate(p, dx, dy):
    return (p[0] + dx, p[1] + dy)


@given(p=points, q=points, b=boxes())
def test_crossing_is_symmetric_in_segment_direction(p, q, b):
    assert segment_crosses_box(p, q, b) == segment_crosses_box(q, p, b)


@given(p=points, q=points, b=boxes(), inset=st.sampled_from([0.0, 1.0, 2.0, 4.0, 8.0]))
def test_crossing_is_symmetric_for_every_inset(p, q, b, inset):
    assert segment_crosses_box(p, q, b, inset) == segment_crosses_box(q, p, b, inset)


@given(
    b=boxes(),
    gap=st.integers(min_value=1, max_value=200),
    side=st.sampled_from(["left", "right", "above", "below"]),
    a=st.integers(min_value=0, max_value=400),
    c=st.integers(min_value=0, max_value=400),
    d=st.integers(min_value=-300, max_value=300),
    e=st.integers(min_value=-300, max_value=300),
)
def test_segment_fully_on_one_side_never_crosses(b, gap, side, a, c, d, e):
    # Both endpoints strictly past one border: the whole segment is outside.
    if side == "left":
        p, q = (b.x - gap - a, b.y + d), (b.x - gap - c, b.y + e)
    elif side == "right":
        p, q = (b.right + gap + a, b.y + d), (b.right + gap + c, b.y + e)
    elif side == "above":
        p, q = (b.x + d, b.y - gap - a), (b.x + e, b.y - gap - c)
    else:
        p, q = (b.x + d, b.bottom + gap + a), (b.x + e, b.bottom + gap + c)
    assert not segment_crosses_box(p, q, b)
    assert not segment_crosses_box(p, q, b, inset=0.0)


@given(
    p=points,
    q=points,
    b=boxes(),
    dx=st.integers(min_value=-500, max_value=500),
    dy=st.integers(min_value=-500, max_value=500),
)
def test_crossing_is_translation_invariant(p, q, b, dx, dy):
    moved = Box(b.id, b.x + dx, b.y + dy, b.w, b.h)
    assert segment_crosses_box(p, q, b) == segment_crosses_box(
        _translate(p, dx, dy), _translate(q, dx, dy), moved
    )


@given(p=points, q=points, b=boxes())
def test_crossing_is_monotone_in_the_inset(p, q, b):
    # A larger inset shrinks the box, so it can only remove crossings.
    if segment_crosses_box(p, q, b, inset=4.0):
        assert segment_crosses_box(p, q, b, inset=2.0)
    if segment_crosses_box(p, q, b, inset=2.0):
        assert segment_crosses_box(p, q, b, inset=0.0)


@given(b=boxes(min_size=12), frac=st.sampled_from([0.25, 0.5, 0.75]))
def test_segment_ending_at_an_interior_point_crosses(b, frac):
    # A segment that starts well outside and ends inside the inset box crosses.
    inside = (b.x + frac * b.w, b.y + frac * b.h)
    start = (b.x - 50.0, inside[1])
    assert segment_crosses_box(start, inside, b)


@given(b=boxes(min_size=12), margin=st.sampled_from([0.0, 0.5, 1.0, 1.5, 1.9]))
def test_leg_riding_inside_the_inset_band_is_not_a_crossing(b, margin):
    # Documented tolerance: a sample counts only when inside the box shrunk by
    # ``inset`` on every side, so a leg within the band along a border is a graze.
    for y in (b.y + margin, b.bottom - margin):
        assert not segment_crosses_box((b.x - 40, y), (b.right + 40, y), b)
    for x in (b.x + margin, b.right - margin):
        assert not segment_crosses_box((x, b.y - 40), (x, b.bottom + 40), b)


@given(b=boxes(min_size=12), frac=st.sampled_from([0.25, 0.5, 0.75]))
def test_leg_through_the_middle_crosses(b, frac):
    y = b.y + frac * b.h
    x = b.x + frac * b.w
    assert segment_crosses_box((b.x - 40, y), (b.right + 40, y), b)
    assert segment_crosses_box((x, b.y - 40), (x, b.bottom + 40), b)


@given(b=boxes(min_size=12), frac=st.sampled_from([0.25, 0.5, 0.75]))
def test_zero_length_segment_crosses_iff_inside_the_inset_box(b, frac):
    inside = (b.x + frac * b.w, b.y + frac * b.h)
    outside = (b.x - 10.0, b.y - 10.0)
    assert segment_crosses_box(inside, inside, b)
    assert not segment_crosses_box(outside, outside, b)


@given(p=points, q=points, b=boxes(min_size=1, max_size=3))
def test_box_swallowed_by_the_inset_is_never_crossed(p, q, b):
    # lo > hi after the inset: "nothing inside" (a box of side < 2 * inset).
    assume(b.w < 2 * _INSET and b.h < 2 * _INSET)
    assert not segment_crosses_box(p, q, b)


@given(b=boxes(), label_band=st.integers(min_value=0, max_value=60))
def test_footprint_grows_only_downward(b, label_band):
    f = b.footprint(label_band)
    assert (f.x, f.y, f.w) == (b.x, b.y, b.w)
    assert f.bottom == b.bottom + label_band
    assert f.id == b.id


@given(b=boxes())
def test_box_center_is_the_midpoint_of_its_corners(b):
    cx, cy = b.center()
    assert (cx - b.x) == (b.right - cx)
    assert (cy - b.y) == (b.bottom - cy)
