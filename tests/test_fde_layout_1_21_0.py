"""1.21.0 FDE layout: on-premises row below the account (FB-FDE-8), opt-in
``band_columns``, coordinate-free callouts and band-group box sizing.

Fixtures are built here; every new behaviour is opt-in or inert for a spec
without a south band, so the shipped examples stay byte-identical.
"""

from __future__ import annotations

from dataclasses import replace

from rule_engine.layout import layout
from rule_engine.layout.model import NodeSpec
from tests.test_regional_band_1_13_0 import _band_spec


def _with_on_prem(spec):
    extra = tuple(
        NodeSpec(
            id=i, role="user", lane="on-premises", region="", slot=k,
            container=None, scope="global", external=True,
        )
        for k, i in enumerate(("u0", "u1"))
    )
    return replace(spec, nodes=spec.nodes + extra)


def test_on_prem_row_sits_below_account_with_south_band():
    placed = layout(_with_on_prem(_band_spec(["b0", "b1", "b2", "b3"])), strict=False)
    acct = placed.containers["acct"]
    for nid in ("u0", "u1"):
        assert placed.nodes[nid].y >= acct.y + acct.h
    assert not [w for w in placed.layout_warnings if "u0" in w or "u1" in w]


def test_on_prem_row_unchanged_without_south_band():
    from rule_engine.layout.place import lift_on_prem_row_below_account, place_and_size

    spec = _with_on_prem(_band_spec(["b0", "b1"], band=None))
    placed, containers = place_and_size(spec)
    assert lift_on_prem_row_below_account(placed, containers, spec) is placed
