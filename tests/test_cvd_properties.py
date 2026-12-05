"""Property tests for ``rule_engine.cvd`` (colour-vision-deficiency simulation)."""

from __future__ import annotations

from hypothesis import assume, given
from hypothesis import strategies as st

from rule_engine import cvd

rgb = st.tuples(*[st.integers(0, 255)] * 3)
grey = st.integers(0, 255).map(lambda v: (v, v, v))
deficiency = st.sampled_from(sorted(cvd.MATRICES))
style_tokens = st.fixed_dictionaries(
    {},
    optional={
        "dashed": st.sampled_from(["0", "1"]),
        "strokeWidth": st.sampled_from(["1", "2", "3"]),
        "endArrow": st.sampled_from(["open", "block"]),
    },
)


@given(rgb, deficiency)
def test_simulate_stays_in_byte_range(c, d):
    out = cvd.simulate(c, d)
    assert len(out) == 3
    assert all(isinstance(v, int) and 0 <= v <= 255 for v in out)


@given(rgb, deficiency)
def test_simulate_is_deterministic(c, d):
    assert cvd.simulate(c, d) == cvd.simulate(c, d)


@given(grey, deficiency)
def test_grey_is_preserved_within_one_level(g, d):
    # Every matrix row sums to 1.0, so achromatic input stays achromatic.
    out = cvd.simulate(g, d)
    assert all(abs(v - g[0]) <= 1 for v in out)


@given(deficiency)
def test_black_and_white_are_fixed_points(d):
    assert cvd.simulate((0, 0, 0), d) == (0, 0, 0)
    assert cvd.simulate((255, 255, 255), d) == (255, 255, 255)


@given(deficiency)
def test_matrix_rows_sum_to_one(d):
    for row in cvd.MATRICES[d]:
        assert abs(sum(row) - 1.0) < 1e-5


@given(rgb, deficiency)
def test_simulation_is_nearly_idempotent(c, d):
    # Not an exact projection (the matrices are not idempotent), so only a
    # loose bound is asserted: a second pass moves the colour less than
    # the maximum perceptual range.
    once = cvd.simulate(c, d)
    twice = cvd.simulate(once, d)
    assert cvd.delta_e(once, twice) < 100.0


@given(rgb, rgb)
def test_delta_e_symmetric(a, b):
    assert cvd.delta_e(a, b) == cvd.delta_e(b, a)


@given(rgb, rgb)
def test_delta_e_non_negative(a, b):
    assert cvd.delta_e(a, b) >= 0.0


@given(rgb)
def test_delta_e_zero_for_identical(c):
    assert cvd.delta_e(c, c) == 0.0


@given(rgb, rgb, rgb)
def test_delta_e_triangle_inequality(a, b, c):
    assert cvd.delta_e(a, c) <= cvd.delta_e(a, b) + cvd.delta_e(b, c) + 1e-9


@given(rgb)
def test_lab_lightness_in_range(c):
    lightness, _a, _b = cvd.to_lab(c)
    assert -1e-6 <= lightness <= 100.0 + 1e-3


@given(rgb, rgb, deficiency)
def test_simulated_delta_e_is_bounded(a, b, d):
    # Simulated colours are still valid sRGB, so CIE76 stays inside the sRGB gamut diameter.
    assert cvd.delta_e(cvd.simulate(a, d), cvd.simulate(b, d)) < 400.0


@given(rgb, rgb)
def test_collapsing_is_symmetric(a, b):
    assert cvd.collapsing_deficiencies(a, b) == cvd.collapsing_deficiencies(b, a)


@given(rgb, rgb)
def test_collapsing_names_are_known_and_sorted(a, b):
    names = cvd.collapsing_deficiencies(a, b)
    assert names == sorted(names)
    assert set(names) <= set(cvd.MATRICES)


@given(rgb, st.tuples(*[st.integers(-3, 3)] * 3))
def test_close_colours_never_collapse(a, d):
    b = tuple(min(255, max(0, v + k)) for v, k in zip(a, d, strict=True))
    assume(cvd.delta_e(a, b) < cvd.DISTINCT_DELTA_E)
    assert cvd.collapsing_deficiencies(a, b) == []


@given(rgb)
def test_identical_colour_never_collapses(c):
    assert cvd.collapsing_deficiencies(c, c) == []


def _hex(c):
    return "#{:02X}{:02X}{:02X}".format(*c)


@given(st.lists(st.tuples(rgb, style_tokens), max_size=6), st.randoms(use_true_random=False))
def test_findings_independent_of_cell_order(items, rnd):
    cells = [
        {"id": f"c{i}", "kind": "edge", "label": "", "style": {"strokeColor": _hex(c), **s}}
        for i, (c, s) in enumerate(items)
    ]
    shuffled = list(cells)
    rnd.shuffle(shuffled)
    assert cvd.colour_blind_findings(cells) == cvd.colour_blind_findings(shuffled)


@given(st.lists(st.tuples(rgb, style_tokens), max_size=6))
def test_findings_are_sorted_known_ids_and_reasoned(items):
    cells = [
        {"id": f"c{i}", "kind": "edge", "label": "", "style": {"strokeColor": _hex(c), **s}}
        for i, (c, s) in enumerate(items)
    ]
    ids = {c["id"] for c in cells}
    for offenders, reason in cvd.colour_blind_findings(cells):
        assert offenders == sorted(offenders)
        assert set(offenders) <= ids
        assert reason.startswith("colour-blind:")


@given(rgb, style_tokens)
def test_single_colour_class_yields_no_finding(c, s):
    cells = [
        {"id": f"c{i}", "kind": "edge", "label": "", "style": {"strokeColor": _hex(c), **s}}
        for i in range(3)
    ]
    assert cvd.colour_blind_findings(cells) == []
