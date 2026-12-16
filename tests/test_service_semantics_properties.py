"""Properties of ``caption-icon-match`` and ``step-target-drawn`` (1.23.0 PR B1).

Findings do not depend on node order, an unrelated node adds nothing to the others, and
linting twice gives identical findings.
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.linter import RULE_CAPTION_ICON_MATCH, RULE_STEP_TARGET_DRAWN, lint
from tests.test_service_semantics_1_23_0 import artifact, build

CAPTIONS = ["Amazon SQS", "Lambda", "ALB-az1", "S3 bucket", "RDS", "Route 53", "Orders API", "x"]
ROLES = [
    "message_queue",
    "serverless_fn",
    "lb",
    "object_store",
    "managed_sql",
    "dns",
    "application",
]
STEPS = ["1. Route 53 resolves", "2. SQS delivers to Lambda", "3. The user waits", "4. S3 stores"]
RULES = (RULE_CAPTION_ICON_MATCH, RULE_STEP_TARGET_DRAWN)

nodes_st = st.lists(
    st.tuples(st.sampled_from(CAPTIONS), st.sampled_from(ROLES)),
    min_size=1,
    max_size=7,
).map(lambda rows: [(f"n{i}", c, r) for i, (c, r) in enumerate(rows)])
flow_st = st.lists(st.sampled_from(STEPS), max_size=4, unique=True).map(sorted)


def _findings(tmp_path: Path, nodes, flow) -> list[tuple[str, tuple[str, ...], str]]:
    result = lint(artifact(tmp_path, build(nodes, flow or None)))
    return sorted(
        (f["rule"], tuple(f["offenders"]), f["reason"])
        for f in result["findings"]
        if f["rule"] in RULES
    )


def _by_node(findings) -> dict[str, str]:
    """caption-icon-match offenders mapped to their reason part (reasons are ';'-joined)."""
    out: dict[str, str] = {}
    for rule, _offenders, reason in findings:
        if rule == RULE_CAPTION_ICON_MATCH:
            for part in reason.split(";"):
                out[part.split(":", 1)[0]] = part
    return out


@given(nodes_st, flow_st, st.randoms(use_true_random=False))
def test_findings_do_not_depend_on_node_order(tmp_path, nodes, flow, rnd) -> None:
    shuffled = list(nodes)
    rnd.shuffle(shuffled)
    a = _findings(tmp_path, nodes, flow)
    b = _findings(tmp_path, shuffled, flow)
    assert _by_node(a) == _by_node(b)
    assert [f for f in a if f[0] == RULE_STEP_TARGET_DRAWN] == [
        f for f in b if f[0] == RULE_STEP_TARGET_DRAWN
    ]


@given(nodes_st, flow_st)
def test_an_unrelated_node_adds_nothing_elsewhere(tmp_path, nodes, flow) -> None:
    before = _findings(tmp_path, nodes, flow)
    extra = [*nodes, ("extra", "Orders API", "application")]
    after = _findings(tmp_path, extra, flow)
    assert _by_node(before) == _by_node(after)
    assert [f for f in before if f[0] == RULE_STEP_TARGET_DRAWN] == [
        f for f in after if f[0] == RULE_STEP_TARGET_DRAWN
    ]


@given(nodes_st, flow_st)
def test_lint_twice_is_identical(tmp_path, nodes, flow) -> None:
    art = artifact(tmp_path, build(nodes, flow or None))
    assert lint(art) == lint(art)
