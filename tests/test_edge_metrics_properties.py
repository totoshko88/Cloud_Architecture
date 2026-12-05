"""Property tests for ``rule_engine.edge_metrics`` (bends, back-edges, dates, protocols)."""

from __future__ import annotations

import datetime as dt

from hypothesis import assume, given
from hypothesis import strategies as st

from rule_engine import edge_metrics as em
from rule_engine.geometry.model import Box, DiagramGeometry, EdgeGeom

coord = st.integers(-500, 500)
points = st.lists(st.tuples(coord, coord), max_size=12)
shift = st.integers(-1000, 1000)
dates = st.dates(min_value=dt.date(1990, 1, 1), max_value=dt.date(2100, 12, 31))


def _fl(poly):
    return [(float(x), float(y)) for x, y in poly]


# ------------------------------------------------------------------ bend_count


@given(points)
def test_bends_non_negative_and_bounded(p):
    assert 0 <= em.bend_count(_fl(p)) <= max(len(p) - 2, 0)


@given(points, shift, shift)
def test_bends_translation_invariant(p, dx, dy):
    moved = [(x + dx, y + dy) for x, y in p]
    assert em.bend_count(_fl(p)) == em.bend_count(_fl(moved))


@given(points)
def test_bends_reversal_invariant(p):
    assert em.bend_count(_fl(p)) == em.bend_count(_fl(p[::-1]))


@given(points, st.integers(1, 8))
def test_bends_scale_invariant(p, k):
    assert em.bend_count(_fl(p)) == em.bend_count(_fl([(x * k, y * k) for x, y in p]))


@given(st.lists(st.tuples(coord, coord), min_size=2, max_size=10), st.data())
def test_bends_unchanged_by_collinear_midpoint(p, data):
    doubled = [(2 * x, 2 * y) for x, y in p]
    i = data.draw(st.integers(0, len(doubled) - 2))
    (x0, y0), (x1, y1) = doubled[i], doubled[i + 1]
    mid = ((x0 + x1) // 2, (y0 + y1) // 2)
    with_mid = doubled[: i + 1] + [mid] + doubled[i + 1 :]
    assert em.bend_count(_fl(doubled)) == em.bend_count(_fl(with_mid))


@given(points, st.data())
def test_bends_unchanged_by_repeated_point(p, data):
    assume(p)
    i = data.draw(st.integers(0, len(p) - 1))
    dup = p[: i + 1] + [p[i]] + p[i + 1 :]
    assert em.bend_count(_fl(p)) == em.bend_count(_fl(dup))


@given(st.tuples(coord, coord), st.tuples(coord, coord), st.integers(0, 6))
def test_straight_run_has_no_bends(a, b, n):
    pts = [(a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k) for k in range(n + 2)]
    assert em.bend_count(_fl(pts)) == 0


@given(st.integers(1, 200), st.integers(1, 200), st.integers(1, 5))
def test_staircase_bend_count(dx, dy, steps):
    pts = [(0, 0)]
    for _ in range(steps):
        x, y = pts[-1]
        pts += [(x + dx, y), (x + dx, y + dy)]
    assert em.bend_count(_fl(pts)) == 2 * steps - 1


# ------------------------------------------------------------------ back-edges

boxes = st.tuples(coord, coord, st.integers(1, 100), st.integers(1, 100))


@st.composite
def geometries(draw):
    n = draw(st.integers(2, 6))
    nodes = {f"n{i}": Box(f"n{i}", *draw(boxes)) for i in range(n)}
    ids = [*nodes, "ghost"]
    edges = []
    for k in range(draw(st.integers(0, 10))):
        s, t = draw(st.sampled_from(ids)), draw(st.sampled_from(ids))
        edges.append(EdgeGeom(f"e{k}", s, t, True, (1.0, 0.5), (0.0, 0.5)))
    return DiagramGeometry(nodes=nodes, edges=edges)


def _moved(geo, dx, dy):
    nodes = {k: Box(b.id, b.x + dx, b.y + dy, b.w, b.h) for k, b in geo.nodes.items()}
    return DiagramGeometry(nodes=nodes, edges=list(geo.edges))


@given(geometries(), st.sampled_from([None, "flow", "network", "deployment"]))
def test_back_edges_bounded_by_routable_total(geo, dtype):
    back, total = em.back_edges(geo, dtype)
    routable = [e for e in geo.edges if e.source in geo.nodes and e.target in geo.nodes]
    assert total == len(routable)
    assert len(back) <= total
    assert back == sorted(back)
    assert set(back) <= {e.id for e in routable}


@given(geometries(), st.sampled_from([None, "network"]), st.randoms(use_true_random=False))
def test_back_edges_order_independent(geo, dtype, rnd):
    edges = list(geo.edges)
    rnd.shuffle(edges)
    other = DiagramGeometry(nodes=geo.nodes, edges=edges)
    assert em.back_edges(geo, dtype) == em.back_edges(other, dtype)


@given(geometries(), shift, shift, st.sampled_from([None, "network"]))
def test_back_edges_translation_invariant(geo, dx, dy, dtype):
    assert em.back_edges(geo, dtype) == em.back_edges(_moved(geo, dx, dy), dtype)


@given(geometries())
def test_north_south_back_edges_are_a_superset(geo):
    flat, total = em.back_edges(geo, None)
    ns, total_ns = em.back_edges(geo, "network")
    assert total == total_ns
    assert set(flat) <= set(ns)


@given(geometries(), st.sampled_from(["network", "NETWORK", "Deployment", "resilience"]))
def test_diagram_type_is_case_insensitive(geo, dtype):
    assert em.back_edges(geo, dtype) == em.back_edges(geo, dtype.lower())


@given(geometries())
def test_reversed_edge_is_never_also_a_back_edge(geo):
    # A back edge has target.right <= source.x, which forces source.right > target.x.
    back, _ = em.back_edges(geo)
    flipped = [EdgeGeom(e.id, e.target, e.source, True, e.exit, e.entry) for e in geo.edges]
    back_flipped, _ = em.back_edges(DiagramGeometry(nodes=geo.nodes, edges=flipped))
    assert not set(back) & set(back_flipped)


@given(geometries(), st.sampled_from([None, "network"]))
def test_excessive_back_edges_matches_thresholds(geo, dtype):
    back, total = em.back_edges(geo, dtype)
    res = em.excessive_back_edges(geo, dtype)
    if res is None:
        assert len(back) < em.MIN_BACK_EDGES or len(back) / max(total, 1) <= em.MAX_BACK_SHARE
    else:
        assert res == (back, total)
        assert len(back) >= em.MIN_BACK_EDGES


@given(geometries(), st.integers(0, 8))
def test_excessive_bends_respects_limit(geo, limit):
    geo.edges = [
        EdgeGeom(e.id, e.source, e.target, True, e.exit, e.entry, [(0.0, 0.0), (5.0, 0.0)])
        for e in geo.edges
    ]
    out = em.excessive_bends(geo, limit)
    assert out == sorted(out)
    assert all(n > limit for _, n in out)


# ------------------------------------------------------------------ protocols


@given(st.sampled_from(em.PROTOCOLS), st.text(alphabet=" -:", max_size=4))
def test_protocol_word_is_detected_in_any_case(proto, pad):
    assert em.has_protocol(f"{pad}{proto}{pad}")
    assert em.has_protocol(proto.upper())


@given(st.text(alphabet="0123456789 .,", max_size=20))
def test_digits_and_punctuation_never_name_a_protocol(text):
    assert not em.has_protocol(text)


# ------------------------------------------------------------------ dates


@given(dates, dates)
def test_is_stale_matches_date_order(a, b):
    assert em.is_stale(a.isoformat(), b.isoformat()) == (a < b)


@given(dates)
def test_is_stale_irreflexive(d):
    assert em.is_stale(d.isoformat(), d.isoformat()) is False


@given(dates, dates)
def test_is_stale_antisymmetric(a, b):
    assert not (
        em.is_stale(a.isoformat(), b.isoformat()) and em.is_stale(b.isoformat(), a.isoformat())
    )


@given(st.one_of(st.none(), st.text(max_size=12)), st.one_of(st.none(), st.just("")))
def test_is_stale_false_without_a_clock(review, today):
    assert em.is_stale(review, today) is False


@given(dates)
def test_review_date_accepts_date_and_string(d):
    assert em.frontmatter_review_date({"next_review_date": d}) == d.isoformat()
    assert em.frontmatter_review_date({"next_review_date": d.isoformat()}) == d.isoformat()
