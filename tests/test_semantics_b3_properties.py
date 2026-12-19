"""Properties of the callout and facts rules (1.24.0 PR B3).

Findings do not depend on callout or fact order, an unrelated callout or fact never changes
another callout's result, and every check is repeatable. No ``max_examples`` override: the
``honest-gates`` profile in ``conftest.py`` applies locally and in CI.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.callout_facts import Fact, _tokens, box_gap, duplicates_flow, unsourced_claims

WORDS = ["order", "queue", "bills", "retry", "since", "march", "2024", "under", "60", "s", "x"]
text_st = st.lists(st.sampled_from(WORDS), min_size=0, max_size=8).map(" ".join)
fact_st = st.builds(Fact, text_st, st.just("https://x.test/a"), st.just("2026-10-01"))
box_st = st.tuples(*(st.integers(-500, 500).map(float) for _ in range(2))).flatmap(
    lambda xy: st.tuples(
        st.just(xy[0]),
        st.just(xy[1]),
        st.integers(1, 300).map(float),
        st.integers(1, 300).map(float),
    )
)


@given(text_st, st.lists(fact_st, max_size=5), st.randoms(use_true_random=False))
def test_claims_are_independent_of_fact_order(text, facts, rnd):
    want = unsourced_claims(text, facts)
    shuffled = list(facts)
    rnd.shuffle(shuffled)
    assert unsourced_claims(text, shuffled) == want


@given(text_st, st.lists(fact_st, max_size=4), fact_st)
def test_an_extra_fact_never_adds_a_claim(text, facts, extra):
    before = unsourced_claims(text, facts)
    after = unsourced_claims(text, [*facts, extra])
    assert set(after) <= set(before)


@given(text_st, text_st, st.lists(fact_st, max_size=3))
def test_claims_of_a_callout_do_not_depend_on_another_callout(a, b, facts):
    alone = unsourced_claims(a, facts)
    unsourced_claims(b, facts)
    assert unsourced_claims(a, facts) == alone


@given(text_st)
def test_a_fact_with_the_callout_text_backs_every_claim(text):
    assert unsourced_claims(text, [Fact(text, "https://x.test/a", "2026-10-01")]) == []


@given(text_st, st.lists(text_st, max_size=4))
def test_duplicates_flow_is_repeatable_and_a_line_matches_itself(text, flow):
    assert duplicates_flow(text, flow) == duplicates_flow(text, flow)
    if len(_tokens(text)) >= 3:
        assert duplicates_flow(text, [*flow, text])[-1] == len(flow)


@given(box_st, box_st)
def test_box_gap_is_symmetric_and_non_negative(a, b):
    assert box_gap(a, b) == box_gap(b, a)
    assert box_gap(a, b) >= 0.0
    assert box_gap(a, a) == 0.0
