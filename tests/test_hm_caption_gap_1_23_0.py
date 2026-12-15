"""1.23.0 (FB-HM-6, FB-HM-11): opt-in corner exits and a tight actor gap.

``build_diagram(corner_exits=True)`` lets the caption-safe pass move an
overloaded source's bottom exit off its own caption (corner band, caption
wrap). ``DiagramSpec.actor_gap="tight"`` pulls the account up to two pads
below a North-South external actor row. Both default to byte-identical output.
The figure is the downstream CI/CD spec from ``tests/hypermark_fixtures.py``;
it uses a built-in stencil, so no icon pack is needed.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.geometry import Box
from rule_engine.layout.base import SpecError
from rule_engine.layout.model import ContainerSpec, DiagramSpec, NodeSpec
from rule_engine.layout.pipeline import layout
from rule_engine.layout.place import close_actor_gap
from tests.hypermark_fixtures import build_xml, cicd_spec, lint_findings

_PAD = 30
_LABEL_BAND = 30


def _own_label_cuts(findings: list[dict[str, object]]) -> int:
    return sum(
        1
        for f in findings
        if f["rule"] == "edge-crosses-label" and f["reason"] == "edge-crosses-own-label"
    )


def _account_y(xml: str) -> int:
    m = re.search(r'id="boundary-account".*?<mxGeometry x="[\d.]+" y="([\d.]+)"', xml, re.S)
    assert m is not None
    return int(float(m.group(1)))


@pytest.fixture(scope="module")
def cap5_docs() -> tuple[str, str]:
    spec = replace(cicd_spec(), face_capacity=5)
    return build_xml(spec), build_xml(spec, corner_exits=True)


def test_corner_exits_clear_the_runner_caption(cap5_docs, tmp_path: Path) -> None:
    plain, corner = cap5_docs
    assert _own_label_cuts(lint_findings(tmp_path, plain, "01-plain.drawio")) == 1
    found = lint_findings(tmp_path, corner, "01-corner.drawio")
    assert _own_label_cuts(found) == 0
    assert not [
        f for f in found if f["severity"] in ("ERROR", "CRITICAL") and f["rule"] != "companion-doc"
    ]


def test_corner_exits_false_is_the_default(cap5_docs) -> None:
    plain, _ = cap5_docs
    assert build_xml(replace(cicd_spec(), face_capacity=5), corner_exits=False) == plain


def test_actor_gap_tight_closes_the_band() -> None:
    fixed = layout(cicd_spec(), strict=False)
    tight = layout(replace(cicd_spec(), actor_gap="tight"), strict=False)
    runner = fixed.nodes["gitlab-runner"]
    caption_bottom = runner.y + runner.h + _LABEL_BAND
    assert fixed.containers["account"].y - caption_bottom == 192
    assert tight.containers["account"].y - caption_bottom == 62
    assert tight.nodes["gitlab-runner"] == runner
    dy = fixed.containers["account"].y - tight.containers["account"].y
    for nid, box in fixed.nodes.items():
        if nid != "gitlab-runner":
            assert tight.nodes[nid].y == box.y - dy
            assert tight.nodes[nid].x == box.x


def test_actor_gap_rejects_unknown_value() -> None:
    with pytest.raises(SpecError, match="actor_gap"):
        layout(replace(cicd_spec(), actor_gap="none"), strict=False)


def test_actor_gap_tight_needs_external_actors() -> None:
    spec = replace(cicd_spec(), actor_gap="tight")
    nodes = tuple(replace(n, external=False) if n.lane == "actors" else n for n in spec.nodes)
    a = layout(replace(spec, nodes=nodes), strict=False)
    b = layout(replace(spec, nodes=nodes, actor_gap="fixed"), strict=False)
    assert a.containers == b.containers and a.nodes == b.nodes


def _gap_spec(actors: int) -> DiagramSpec:
    nodes = tuple(
        NodeSpec(f"a{i}", "users", "actors", "", i, external=True) for i in range(actors)
    ) + (NodeSpec("n0", "fn", "workers", "a", 0, container="region-a"),)
    containers = (
        ContainerSpec("account", "account", "", None, "account"),
        ContainerSpec("region-a", "region", "a", "account", "region"),
    )
    return DiagramSpec(
        "g", "g", "north-south", nodes, (), containers, ("Flow",), "g", actor_gap="tight"
    )


@settings(max_examples=100, deadline=None)
@given(
    actors=st.integers(min_value=1, max_value=3),
    actor_y=st.integers(min_value=0, max_value=20).map(lambda k: 40 + 10 * k),
    drop=st.integers(min_value=0, max_value=40).map(lambda k: 10 * k),
)
def test_close_actor_gap_is_deterministic_and_tight(actors: int, actor_y: int, drop: int) -> None:
    """Pure, deterministic, idempotent; actors stay put, the rest moves as one."""
    spec = _gap_spec(actors)
    acct_y = -(-(actor_y + 78 + _LABEL_BAND + 2 * _PAD) // 10) * 10 + drop
    placed = {f"a{i}": Box(f"a{i}", 60 + 220 * i, actor_y, 78, 78) for i in range(actors)}
    placed["n0"] = Box("n0", 120, acct_y + 120, 78, 78)
    containers = {
        "account": Box("account", 30, acct_y, 600, 300),
        "region-a": Box("region-a", 60, acct_y + 60, 540, 220),
    }
    first = close_actor_gap(placed, containers, spec)
    assert first == close_actor_gap(dict(placed), dict(containers), spec)
    out_nodes, out_boxes = first
    for i in range(actors):
        assert out_nodes[f"a{i}"] == placed[f"a{i}"]
    gap = out_boxes["account"].y - (actor_y + 78 + _LABEL_BAND)
    assert 2 * _PAD <= gap < 2 * _PAD + 10
    dy = containers["account"].y - out_boxes["account"].y
    assert dy >= 0 and dy % 10 == 0
    assert out_nodes["n0"].y == placed["n0"].y - dy
    assert out_boxes["region-a"].y == containers["region-a"].y - dy
    assert close_actor_gap(out_nodes, out_boxes, spec) == first
    fixed = replace(spec, actor_gap="fixed")
    assert close_actor_gap(placed, containers, fixed) == (placed, containers)
