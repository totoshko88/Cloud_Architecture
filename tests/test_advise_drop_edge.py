"""1.22.0: ``rule-engine-advise`` ranks edges to drop when over the crossing cap."""

from __future__ import annotations

from rule_engine.advise_cli import _drop_plan


def test_within_cap_gives_no_advice() -> None:
    assert _drop_plan([("a", "b")], 4, frozenset()) is None
    assert _drop_plan([], 0, frozenset()) is None


def test_ranks_by_crossing_pairs_and_plans_until_under_cap() -> None:
    # e1 crosses e2, e3, e4; e5 crosses e2. 4 crossings on 5 edges: cap 2.5.
    pairs = [("e1", "e2"), ("e1", "e3"), ("e1", "e4"), ("e2", "e5")]
    adv = _drop_plan(pairs, 5, frozenset())
    assert adv is not None
    assert adv["edges"][0] == {"edge": "e1", "crossing_pairs": 3}
    assert adv["alone_under_cap"] == ["e1", "e2"]
    assert adv["plan"] == ["e1"]


def test_cross_band_pairs_count_as_headroom() -> None:
    pairs = [("e1", "e2"), ("e1", "e3"), ("e1", "e4")]
    assert _drop_plan(pairs, 4, frozenset()) is not None
    assert _drop_plan(pairs, 4, frozenset({"e1"})) is None
