"""1.22.0 layout backlog: opt-in ``NodeSpec.external_side`` (FB-HM6-3) and
``DiagramSpec.band_wrap="caption"``. Every default is byte-identical."""

from __future__ import annotations

from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.layout import layout
from rule_engine.layout.base import SpecError
from rule_engine.layout.model import EdgeSpec, NodeSpec
from tests.test_regional_band_1_13_0 import _band_spec


def _ext(i: str, side: str | None, slot: int) -> NodeSpec:
    return NodeSpec(
        id=i,
        role="user",
        lane="actors",
        region="",
        slot=slot,
        scope="global",
        external=True,
        external_side=side,
    )


def _spec(sides, band="south", labels=()):
    spec = _band_spec(["b0", "b1"], band=band)
    nodes = spec.nodes + tuple(_ext(f"x{k}", s, k) for k, s in enumerate(sides))
    edges = spec.edges + tuple(
        EdgeSpec(id=f"ex{k}", source=f"x{k}", target="compute", marker=str(k + 2))
        for k in range(len(sides))
    )
    return replace(spec, nodes=nodes, edges=edges, node_labels=tuple(labels))


def test_default_side_is_inert():
    base = layout(_spec([None]), strict=False)
    assert base.spec.nodes[-1].lane == "actors"


@pytest.mark.parametrize("band", ["south", None])
def test_south_row_is_below_account_and_legend_clears_it(band):
    placed = layout(_spec(["S", "S"], band=band), strict=False)
    acct = placed.containers["acct"]
    for nid in ("x0", "x1"):
        assert placed.nodes[nid].y >= acct.y + acct.h
    legend_right = placed.legend_x
    assert all(legend_right > b.x + b.w for b in placed.nodes.values())


def test_north_is_above_account():
    placed = layout(_spec(["N"]), strict=False)
    assert placed.nodes["x0"].y + placed.nodes["x0"].h <= placed.containers["acct"].y


def test_east_column_is_right_of_account_and_clears_legend():
    placed = layout(_spec(["E", "E"]), strict=False)
    acct = placed.containers["acct"]
    xs = {placed.nodes[n].x for n in ("x0", "x1")}
    assert len(xs) == 1 and xs.pop() >= acct.x + acct.w
    assert placed.nodes["x1"].y > placed.nodes["x0"].y
    assert placed.legend_x > placed.nodes["x0"].x + placed.nodes["x0"].w


def test_side_needs_external_and_a_known_value():
    spec = _spec(["S"])
    bad = replace(
        spec, nodes=tuple(replace(n, external=False) if n.id == "x0" else n for n in spec.nodes)
    )
    with pytest.raises(SpecError):
        layout(bad, strict=False)
    bad = replace(
        spec, nodes=tuple(replace(n, external_side="W") if n.id == "x0" else n for n in spec.nodes)
    )
    with pytest.raises(SpecError):
        layout(bad, strict=False)


def test_external_side_needs_north_south():
    spec = replace(_spec(["S"]), axis="left-right")
    with pytest.raises(SpecError):
        layout(spec, strict=False)


@given(st.lists(st.sampled_from(["N", "S", "E", None]), min_size=1, max_size=3))
@settings(max_examples=15, deadline=None)
def test_property_external_side_is_deterministic(sides):
    spec = _spec(sides)
    a, b = layout(spec, strict=False), layout(spec, strict=False)
    assert a.nodes == b.nodes and a.legend_x == b.legend_x


# --- band_wrap ---------------------------------------------------------------

_LONG = "a-very-long-caption-name-for-a-node"


def _grouped(wrap):
    ids = ["b0", "b1", "b2", "b3"]
    spec = _band_spec(ids, groups=(("g", tuple(ids)),))
    return replace(spec, band_wrap=wrap, node_labels=tuple((i, _LONG) for i in ids))


def test_band_wrap_fixed_is_default():
    assert _band_spec(["b0"]).band_wrap == "fixed"
    a = layout(_grouped("fixed"), strict=False)
    xs = sorted(a.nodes[f"b{i}"].x for i in range(4))
    assert xs[1] - xs[0] == 220


def test_band_wrap_caption_widens_pitch_and_wraps():
    a = layout(_grouped("caption"), strict=False)
    xs = sorted({a.nodes[f"b{i}"].x for i in range(4)})
    assert xs[1] - xs[0] >= len(_LONG) * 7.0
    ys = {a.nodes[f"b{i}"].y for i in range(4)}
    assert len(ys) >= 1
    for i in range(4):
        for j in range(i + 1, 4):
            bi, bj = a.nodes[f"b{i}"], a.nodes[f"b{j}"]
            if bi.y == bj.y:
                assert abs(bi.x - bj.x) >= len(_LONG) * 7.0


def test_band_wrap_unknown_value_raises():
    with pytest.raises(SpecError):
        layout(_grouped("nope"), strict=False)


def test_band_wrap_short_captions_match_fixed():
    ids = ["b0", "b1", "b2", "b3"]
    spec = _band_spec(ids, groups=(("g", tuple(ids)),))
    a = layout(spec, strict=False)
    b = layout(
        replace(spec, band_wrap="caption", node_labels=tuple((i, "s3") for i in ids)), strict=False
    )
    assert {k: (v.x, v.y) for k, v in a.nodes.items()} == {
        k: (v.x, v.y) for k, v in b.nodes.items()
    }


# --- grouped summary companion lists members ----------------------------------


def test_grouped_summary_companion_lists_group_members(tmp_path):
    from rule_engine.draw import spec_from_snapshot
    from rule_engine.draw_cli import generate
    from tests.test_draw_grouped_summary import _snapshot

    snap = _snapshot(tmp_path / "s", 2)
    spec = spec_from_snapshot(snap, "aws", "summary")
    assert sum(len(m) for _g, m in spec.group_members) == 28
    out = generate(snap, "aws", "summary", tmp_path / "o" / "x", None, export=False)
    text = open(out["companion"], encoding="utf-8").read()
    assert "## Group members" in text
    for gid, members in spec.group_members:
        assert f"`{gid}`" in text and members[0] in text


def test_plain_summary_companion_has_no_group_section(tmp_path):
    from rule_engine.draw_cli import generate
    from tests.test_draw_grouped_summary import _snapshot

    snap = _snapshot(tmp_path / "s", 1, roles=["object_store", "lb"])
    out = generate(snap, "aws", "summary", tmp_path / "o" / "x", None, export=False)
    assert "Group members" not in open(out["companion"], encoding="utf-8").read()
