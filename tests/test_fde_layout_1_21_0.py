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


def _grouped(columns=(), **kw):
    spec = _band_spec(
        ["b0", "b1", "b2", "b3"], groups=(("g", ("b0", "b1", "b2", "b3")),)
    )
    return layout(replace(spec, band_columns=columns, **kw), strict=False)


def _xs(placed):
    return [placed.nodes[f"b{i}"].x for i in range(4)]


def test_band_columns_default_keeps_slot_order():
    xs = _xs(_grouped())
    assert xs == sorted(xs)


def test_band_columns_reorders_inside_group_and_is_deterministic():
    cols = (("g", ("b3", "b1")),)
    a, b = _grouped(cols), _grouped(cols)
    assert _xs(a) == _xs(b)
    x = dict(zip(("b0", "b1", "b2", "b3"), _xs(a)))
    assert x["b3"] < x["b1"] < x["b0"] < x["b2"]
    assert len({a.nodes[n].y for n in x}) == 1


def test_band_columns_survives_band_order_auto():
    spec = _band_spec(
        ["b0", "b1", "b2", "b3"],
        groups=(("g", ("b0", "b1")), ("h", ("b2", "b3"))),
    )
    nodes = tuple(
        replace(n, band_row=1) if n.id in ("b2", "b3") else n for n in spec.nodes
    )
    spec = replace(spec, nodes=nodes, band_columns=(("h", ("b3", "b2")),))
    for mode in ("declared", "auto"):
        placed = layout(replace(spec, band_order=mode), strict=False)
        assert placed.nodes["b3"].x < placed.nodes["b2"].x, mode
        assert placed.nodes["b0"].x < placed.nodes["b1"].x, mode


def test_band_columns_ignores_unknown_group_and_foreign_ids():
    base = _xs(_grouped())
    assert _xs(_grouped((("nope", ("b3",)),))) == base


def _group_box(xml):
    import re

    m = re.search(r'x="(-?\d+)" y="-?\d+" width="(\d+)"', xml)
    assert m is not None
    return int(m.group(1)), int(m.group(1)) + int(m.group(2))


def test_band_group_box_encloses_wide_member_captions():
    from rule_engine.diagram_layout import ICON_SIZE, Node, band_group_cells
    from rule_engine.text_metrics import caption_text_width

    label = "Amazon Elastic Container Registry"
    nodes = [Node(id="n0", label=label, x=300, y=100, render="x")]
    x0, x1 = _group_box(band_group_cells((("g", ("n0",)),), nodes))
    cx = 300 + ICON_SIZE / 2
    half = caption_text_width(label, font_px=12) / 2
    assert x0 <= cx - half and x1 >= cx + half


def test_band_group_box_unchanged_for_short_captions():
    from rule_engine.diagram_layout import ICON_SIZE, Node, band_group_cells

    nodes = [Node(id="n0", label="S3", x=300, y=100, render="x")]
    x0, x1 = _group_box(band_group_cells((("g", ("n0",)),), nodes))
    assert (x0, x1) == (300 - 20, 300 + ICON_SIZE + 20)


def test_wrap_node_captions_uses_the_band_group_box_width():
    from rule_engine.diagram_layout import Node, _wrap_node_captions

    nodes = [Node(id="n0", label="AWS Trusted Advisor checks", x=300, y=100, render="x")]
    assert _wrap_node_captions(nodes, [], 2)[0].label == nodes[0].label
    wrapped = _wrap_node_captions(nodes, [], 2, (("g", ("n0",)),))[0].label
    assert "<br>" in wrapped


def test_two_line_caption_in_last_band_row_stays_inside_region():
    from rule_engine.diagram_layout import ICON_SIZE, _BAND_GROUP_PAD
    from rule_engine.geometry import caption_band

    spec = _band_spec(["b0", "b1"], groups=(("g", ("b0", "b1")),))
    spec = replace(spec, node_labels=(("b1", "AWS Trusted<br>Advisor"),))
    placed = layout(spec, strict=False)
    region = placed.containers["region"]
    n = placed.nodes["b1"]
    group_bottom = n.y + ICON_SIZE + caption_band("AWS Trusted<br>Advisor") + _BAND_GROUP_PAD
    assert group_bottom <= region.y + region.h
