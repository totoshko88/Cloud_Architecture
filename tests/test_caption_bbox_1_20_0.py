"""Container sizing uses the real caption band (FB-FDE-13)."""

from __future__ import annotations

from rule_engine.geometry import LABEL_BAND, Box
from rule_engine.geometry.captions import caption_band
from rule_engine.layout import pipeline
from rule_engine.layout.base import _bbox
from rule_engine.layout.model import ContainerSpec, DiagramSpec, EdgeSpec, NodeSpec


def test_bbox_without_labels_keeps_the_one_line_band() -> None:
    box = Box("n", 100, 200, 78, 78)
    assert _bbox([box])[3] == 200 + 78 + LABEL_BAND
    assert _bbox([box], {"other": "x<br>y"})[3] == 200 + 78 + LABEL_BAND
    assert _bbox([box], {"n": "One line"})[3] == 200 + 78 + LABEL_BAND


def test_bbox_grows_by_one_line_per_break() -> None:
    box = Box("n", 100, 200, 78, 78)
    two = _bbox([box], {"n": "AWS Trusted<br>Advisor"})
    assert two[3] == 200 + 78 + caption_band("AWS Trusted<br>Advisor")
    assert two[3] > _bbox([box])[3]


def _spec(label: str) -> DiagramSpec:
    nodes = (
        NodeSpec("a", "fn", "actors", "", 0),
        NodeSpec("b", "fn", "workers", "a", 0, container="vpc-a"),
    )
    edges = (EdgeSpec("e1", "a", "b", "1"),)
    containers = (
        ContainerSpec("acct", "account", "", None, "account"),
        ContainerSpec("vpc-a", "vpc", "a", "acct", "vpc"),
    )
    return DiagramSpec(
        "cb",
        "cb",
        "north-south",
        nodes,
        edges,
        containers,
        ("Flow", "1. a to b"),
        "cb",
        node_labels=(("a", "A"), ("b", label)),
    )


def test_container_clears_a_two_line_caption_on_its_last_row() -> None:
    one = pipeline.layout(_spec("Trusted Advisor"))
    two = pipeline.layout(_spec("AWS Trusted<br>Advisor"))
    for placed, label in ((one, "Trusted Advisor"), (two, "AWS Trusted<br>Advisor")):
        node, box = placed.nodes["b"], placed.containers["vpc-a"]
        assert box.bottom >= node.bottom + caption_band(label) + 30
    assert two.containers["vpc-a"].h - one.containers["vpc-a"].h == caption_band(
        "AWS Trusted<br>Advisor"
    ) - caption_band("Trusted Advisor")
