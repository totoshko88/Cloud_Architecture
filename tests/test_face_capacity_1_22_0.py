"""1.22.0 (FB-21/47/84): opt-in ``DiagramSpec.face_capacity`` keeps a 4th contact on a face."""

from dataclasses import replace

import pytest

from rule_engine import layout_engine as le
from rule_engine.layout.contacts import _bands, spread_contacts
from rule_engine.layout.model import DiagramSpec, EdgeSpec, NodeSpec


def _spec(n: int = 4, capacity: int = 3) -> DiagramSpec:
    nodes = (NodeSpec("hub", "fn", "workers", "", 4),) + tuple(
        NodeSpec(f"t{i}", "obj", "data", "", i) for i in range(n)
    )
    edges = tuple(EdgeSpec(f"e{i + 1}", "hub", f"t{i}", str(i + 1)) for i in range(n))
    flow = ("Flow",) + tuple(f"{i + 1}. step" for i in range(n))
    return DiagramSpec(
        "cap",
        "cap",
        "north-south",
        nodes,
        edges,
        (),
        flow,
        "cap",
        order="manual",
        face_capacity=capacity,
    )


def _face_counts(placed):
    counts: dict[str, int] = {}
    for pe in placed.edges:
        face = "bottom" if pe.exit[1] >= 1.0 else "right"
        counts[face] = counts.get(face, 0) + 1
    return counts


def test_default_capacity_is_unchanged():
    placed = le.layout(_spec(), strict=True)
    assert max(_face_counts(placed).values()) <= 3
    assert not [w for w in placed.layout_warnings if w.startswith("over-connected")]


def test_capacity_4_keeps_four_contacts_and_warns_non_strict():
    placed = le.layout(_spec(capacity=4))
    assert max(_face_counts(placed).values()) == 4
    warned = [w for w in placed.layout_warnings if w.startswith("over-connected:hub:")]
    assert len(warned) == 1


def test_capacity_4_strict_is_silent():
    placed = le.layout(_spec(capacity=4), strict=True)
    assert not [w for w in placed.layout_warnings if w.startswith("over-connected")]


def test_capacity_is_deterministic():
    a = le.layout(_spec(capacity=4))
    b = le.layout(replace(_spec(capacity=4)))
    assert [(e.exit, e.entry, e.points) for e in a.edges] == [
        (e.exit, e.entry, e.points) for e in b.edges
    ]


def test_bands_are_distinct_and_far_enough():
    for n in (4, 5):
        bands = _bands(n)
        assert all(
            b - a >= 0.2 - 1e-9 for a, b in zip(sorted(bands), sorted(bands)[1:], strict=False)
        )
    assert _bands(3) == [0.5, 0.25, 0.75]


def test_spread_contacts_over_capacity_raises():
    from rule_engine.layout.contacts import OverConnectedError

    group = [(f"e{i}", (1.0, 0.5)) for i in range(5)]
    assert len(spread_contacts(group[:4], 4)) == 4
    with pytest.raises(OverConnectedError):
        spread_contacts(group, 4)


def test_invalid_capacity_is_a_spec_error():
    with pytest.raises(le.SpecError):
        le.layout(_spec(capacity=6))
