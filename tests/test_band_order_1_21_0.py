"""1.21.0: opt-in ``band_order="auto"`` (consolidated item 2b)."""

from __future__ import annotations

import dataclasses

import pytest

from rule_engine.layout import band_order as bo
from rule_engine.layout.base import SpecError
from rule_engine.layout.ordering import _evaluate
from rule_engine.layout.pipeline import layout
from tests.band_fixtures import band_spec

# Four one-row groups; the edges run from group "c" to "a" and "d" to "b", so the
# declared order a, b, c, d is full of rising edges that a better stacking removes.
_GROUPS = [
    ("A", [(0, ["a1", "a2"])]),
    ("B", [(1, ["b1", "b2"])]),
    ("C", [(2, ["c1", "c2"])]),
    ("D", [(3, ["d1", "d2"])]),
]
_PAIRS = [("vpce", "c1"), ("c1", "a1"), ("c2", "a2"), ("a1", "b1"), ("d1", "b2")]


def _spec(**kw):
    return band_spec(_GROUPS, _PAIRS, **kw)


def test_default_is_declared() -> None:
    assert _spec().band_order == "declared"
    assert _spec().band_order_top_k == 2
    assert _spec().band_order_cap == 5040


def test_apply_band_order_keeps_the_row_pool_and_group_shape() -> None:
    spec = band_spec([("A", [(0, ["a1"]), (2, ["a2"])]), ("B", [(5, ["b1"])])])
    flipped = bo.apply_band_order(spec, (1, 0))
    rows = {n.id: n.band_row for n in flipped.nodes}
    assert rows["b1"] == 0
    assert (rows["a1"], rows["a2"]) == (2, 5)  # A keeps its two-row shape, gap kept
    assert flipped.band_order == "declared"
    assert bo.apply_band_order(spec, (0, 1)).nodes == spec.nodes


def test_apply_band_order_rejects_a_bad_permutation() -> None:
    with pytest.raises(ValueError):
        bo.apply_band_order(_spec(), (0, 1, 2))


def test_rank_is_total_and_best_first() -> None:
    ranked = bo.rank(_spec())
    assert len(ranked) == 24
    assert ranked == sorted(ranked)
    assert len({p for _k, p in ranked}) == 24
    declared_key = _evaluate(_spec())
    assert ranked[0][0] <= declared_key


def test_rank_is_the_same_on_repeat_and_under_the_cap_it_is_a_climb() -> None:
    assert bo.rank(_spec()) == bo.rank(_spec())
    capped = bo.rank(_spec(), cap=5)  # 4! = 24 > 5: hill climb, at most 5 evaluations
    assert 1 <= len(capped) <= 5
    assert capped == bo.rank(_spec(), cap=5)
    assert capped == sorted(capped)


def test_a_pinned_group_keeps_its_position() -> None:
    spec = _spec()
    nodes = tuple(dataclasses.replace(n, pinned=True) if n.id == "b1" else n for n in spec.nodes)
    pinned = dataclasses.replace(spec, nodes=nodes)
    assert all(p.index(1) == 1 for _k, p in bo.rank(pinned))


@pytest.mark.parametrize(
    "spec",
    [
        band_spec([("A", [(0, ["a1"])])]),  # one group
        band_spec([("A", [(0, ["a1"])]), ("B", [(0, ["b1"])])]),  # groups share a row
        band_spec([("A", [(0, ["a1"])]), ("B", [(1, ["b1"])])], ungrouped=[(1, "u1")]),
    ],
)
def test_unsearchable_band_is_skipped_with_a_reason(spec) -> None:
    assert bo.rank(spec) == []
    placed = layout(dataclasses.replace(spec, band_order="auto"), strict=False)
    assert placed.order_report[0].startswith("band-order: auto skipped (")


def test_unknown_mode_is_a_spec_error() -> None:
    with pytest.raises(SpecError):
        layout(_spec(), band_order="best")


def test_auto_lays_out_in_the_reported_order_and_is_frozen_in_the_spec() -> None:
    placed = layout(_spec(band_order="auto", band_order_top_k=1), strict=False)
    assert placed.order_report[0].startswith("band-order: auto chose group order ")
    assert placed.order_report[1].startswith("band-order: freeze with ")
    assert placed.spec.band_order == "declared"
    # laying the frozen spec out again reproduces the same placement
    again = layout(placed.spec, strict=False)
    assert {k: (b.x, b.y) for k, b in again.nodes.items()} == {
        k: (b.x, b.y) for k, b in placed.nodes.items()
    }


def test_keyword_overrides_the_spec_field() -> None:
    placed = layout(_spec(band_order_top_k=1), strict=False, band_order="auto")
    assert placed.order_report[0].startswith("band-order: auto chose")
    plain = layout(
        _spec(band_order="auto", band_order_top_k=1), strict=False, band_order="declared"
    )
    assert not any(line.startswith("band-order") for line in plain.order_report)


# --- Acceptance A2: the 27-node, 25-edge, 7-group target architecture ------------------


def _a2_blocking(tmp_path, spec) -> tuple[list[dict], str]:
    from tests.hypermark_fixtures import build_xml, lint_findings

    xml = build_xml(spec)
    (tmp_path / "01-hm.diagram.md").write_text(
        "---\ndiagram_class: landscape\nsummary_of: 00-hm-summary\n---\n", encoding="utf-8"
    )
    findings = lint_findings(tmp_path, xml)
    return [f for f in findings if f["severity"] in ("ERROR", "CRITICAL")], xml


@pytest.mark.slow
def test_a2_declared_swept_order_fails(tmp_path) -> None:
    """The control: the figure declared in ``SWEPT_ORDER`` (a bad hand sweep, proxy
    rank 300 of 5040, see ``tests/hypermark_target.py``) draws all 25 edges but
    carries at least one ERROR with ``band_order`` off. About 1 to 2 minutes."""
    from tests.hypermark_target import PAIRS, target_spec

    blocking, xml = _a2_blocking(tmp_path, target_spec(band_order="declared"))
    assert xml.count('edge="1"') == len(PAIRS) == 25
    assert len(blocking) >= 1


@pytest.mark.slow
def test_a2_target_architecture_lays_out_clean_with_auto_band_order(tmp_path) -> None:
    """Same declared order as the control; ``auto`` must find a clean order on its
    own: 27 nodes, 25 of 25 edges drawn, no ERROR in the linter. About 2 to 4
    minutes (a few full layouts plus the finishing passes)."""
    from tests.hypermark_target import PAIRS, target_spec

    spec = target_spec(band_order="auto")
    blocking, xml = _a2_blocking(tmp_path, spec)
    assert blocking == []
    assert xml.count('edge="1"') == len(PAIRS) == 25
    assert len(spec.nodes) == 27


@pytest.mark.slow
@pytest.mark.xfail(
    strict=False,
    reason=(
        "FB-HM7-1: 31 nodes / 30 edges. Measured on 1.21.0 (band_order_cap 5040 and 40320 "
        "gave the same result): 30 of 30 edges drawn but 3 ERRORs (edge-crossing-excess "
        "crossings-over-hard-cap:23/30, edge-routing knee-through-dlq, collinear-edges "
        "cross-source-overlap:2), about 10.5 minutes. Group order alone cannot cure it; "
        "needs edge capacity (1.22.0) or a looser hard cap per class."
    ),
)
def test_a2_v09_variant_with_messaging_band(tmp_path) -> None:
    """Documented gap: the v0.9 figure (SQS, DLQ, AppConfig, CloudFront added)."""
    from tests.hypermark_fixtures import build_xml, lint_findings
    from tests.hypermark_target import target_spec

    spec = target_spec(v09=True, band_order="auto")
    assert (len(spec.nodes), len(spec.edges)) == (31, 30)
    xml = build_xml(spec)
    (tmp_path / "01-hm.diagram.md").write_text(
        "---\ndiagram_class: landscape\nsummary_of: 00-hm-summary\n---\n", encoding="utf-8"
    )
    findings = lint_findings(tmp_path, xml)
    assert xml.count('edge="1"') == 30
    assert [f for f in findings if f["severity"] in ("ERROR", "CRITICAL")] == []
