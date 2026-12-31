"""1.27.0: ``flow-steps-long`` (research/48).

Hand-written draw.io only: no icon assets are read.
"""

from __future__ import annotations

from dataclasses import replace

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.linter import (
    FLOW_STEPS_ON_CANVAS_MAX,
    RULE_FLOW_STEPS_LONG,
    RULES,
    Artifact,
    Severity,
    _check_flow_steps_long,
)


def _art(steps: int, *, cls: str = "flow", source: str = "canvas") -> Artifact:
    lines = ("Flow", *(f"{n}. step {n}" for n in range(1, steps + 1)))
    return replace(
        Artifact(path="t.drawio", kind="diagram"),
        diagram_class=cls,
        flow_source=source,
        flow_legend_lines=lines,
    )


def test_rule_is_registered_as_warning_on_both_classes() -> None:
    specs = {r.name: r for r, _fn in RULES}
    assert RULE_FLOW_STEPS_LONG == "flow-steps-long"
    assert specs[RULE_FLOW_STEPS_LONG].default is Severity.WARNING
    assert specs[RULE_FLOW_STEPS_LONG].landscape is None


def test_long_canvas_list_on_a_flow_is_reported() -> None:
    hit = _check_flow_steps_long(_art(FLOW_STEPS_ON_CANVAS_MAX + 1))
    assert hit and hit.reason == f"flow-steps-long:{FLOW_STEPS_ON_CANVAS_MAX + 1}"
    assert hit.offenders == ()


def test_limit_itself_is_clean() -> None:
    assert not _check_flow_steps_long(_art(FLOW_STEPS_ON_CANVAS_MAX))


def test_landscape_is_not_judged() -> None:
    assert not _check_flow_steps_long(_art(30, cls="landscape"))


def test_companion_held_list_is_not_judged() -> None:
    assert not _check_flow_steps_long(_art(30, source="companion"))


def test_a_ranged_line_counts_every_step() -> None:
    art = replace(_art(0), flow_legend_lines=("Flow", "1-13. everything"))
    hit = _check_flow_steps_long(art)
    assert hit and hit.reason == "flow-steps-long:13"


@given(st.integers(min_value=0, max_value=40))
def test_fires_exactly_above_the_limit(n: int) -> None:
    assert bool(_check_flow_steps_long(_art(n))) is (n > FLOW_STEPS_ON_CANVAS_MAX)
