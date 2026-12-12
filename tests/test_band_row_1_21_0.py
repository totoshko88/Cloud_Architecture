"""1.21.0: ``band_row`` governs the row order of a south band, not the group index."""

from __future__ import annotations

from rule_engine.layout.ordering import _positions
from tests.band_fixtures import band_spec


def _y(spec, nid):
    boxes = _positions(spec)
    assert boxes is not None
    return boxes[nid].y


def test_group_declared_first_but_on_a_later_row_is_laid_below() -> None:
    spec = band_spec([("Late", [(1, ["a1", "a2"])]), ("Early", [(0, ["b1", "b2"])])])
    assert _y(spec, "b1") < _y(spec, "a1")
    assert _y(spec, "b1") == _y(spec, "b2")
    assert _y(spec, "a1") == _y(spec, "a2")


def test_declaration_order_is_kept_when_rows_agree() -> None:
    spec = band_spec([("First", [(0, ["a1"])]), ("Second", [(1, ["b1"])])])
    assert _y(spec, "a1") < _y(spec, "b1")


def test_equal_rows_keep_declaration_order_byte_for_byte() -> None:
    """band_row unset (all 0): groups by declaration index, as before 1.21.0."""
    spec = band_spec([("G0", [(0, ["a1"])]), ("G1", [(0, ["b1"])])])
    boxes = _positions(spec)
    assert boxes is not None
    assert boxes["a1"].x < boxes["b1"].x
    assert boxes["a1"].y == boxes["b1"].y


def test_ungrouped_node_follows_its_own_row() -> None:
    spec = band_spec([("G", [(1, ["g1"])])], ungrouped=[(0, "u1")])
    assert _y(spec, "u1") < _y(spec, "g1")
