"""1.23.0 (FB-49, FB-80, FB-110; PR A2 part 1): explicit ``Node.label_side``.

``label_side`` is ``bottom`` (default, byte-identical), ``top``, ``right`` or
``left``. The builder writes the label tokens, ``rule-engine-relayout`` and the
lint read the side back from the cell style, and the footprint / container
sizing / caption lint boxes follow it. Built-in stencil, so no icon pack needed.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.cli import parse_artifacts
from rule_engine.diagram_layout import Boundary, Edge, Node, build_diagram, builtin_icon
from rule_engine.drawio_model import parse_drawio
from rule_engine.geometry import Box, build_geometry
from rule_engine.geometry.captions import (
    LABEL_SIDES,
    caption_box,
    label_side_of_style,
    label_side_style,
    node_footprint,
    side_caption_box,
)
from rule_engine.layout.base import SpecError
from rule_engine.layout.model import ContainerSpec, DiagramSpec, EdgeSpec, NodeSpec
from rule_engine.layout.pipeline import layout
from rule_engine.linter import lint
from rule_engine.relayout_cli import relayout_text

_ICON = builtin_icon("shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;")
_LANES = ("edge", "router", "workers", "data")
_LABELS = {
    "ingress": "ingress gateway",
    "service": "order service",
    "worker": "batch worker",
    "store": "order store",
}


def _spec(side: str = "bottom") -> DiagramSpec:
    ids = list(_LABELS)
    nodes = tuple(
        NodeSpec(
            id=i,
            role="lambda_function",
            lane=lane,
            region="a",
            slot=0,
            container="region-a",
            label_side=side,
        )
        for i, lane in zip(ids, _LANES, strict=True)
    )
    edges = tuple(
        EdgeSpec(f"e{k}", a, b, str(k))
        for k, (a, b) in enumerate(zip(ids, ids[1:], strict=False), 1)
    )
    return DiagramSpec(
        diagram_id="ls",
        diagram_name="ls",
        axis="north-south",
        nodes=nodes,
        edges=edges,
        containers=(
            ContainerSpec(
                id="account", kind="account", region="", parent=None, label_key="account"
            ),
            ContainerSpec(
                id="region-a", kind="region", region="a", parent="account", label_key="region"
            ),
        ),
        flow_lines=("Flow", *(f"{k}. step {k} (HTTPS)" for k in range(1, 4))),
        title="aws ls — 111111111111 / us-east-1 | 2026-12-09 | v1",
        flow_steps="box",
        node_labels=tuple(sorted(_LABELS.items())),
    )


def _build(spec: DiagramSpec) -> str:
    placed = layout(spec, strict=False)
    side = {n.id: n.label_side for n in spec.nodes}
    boundaries = [
        Boundary(
            id=f"boundary-{c.id}",
            label=c.id,
            x=int(placed.containers[c.id].x),
            y=int(placed.containers[c.id].y),
            w=int(placed.containers[c.id].w),
            h=int(placed.containers[c.id].h),
            style="rounded=0;dashed=1;fillColor=none;strokeColor=#545B64;fontColor=#545B64;verticalAlign=top;align=left;",
            kind=c.kind,
        )
        for c in spec.containers
    ]
    nodes = [
        Node(
            id=n.id,
            label=_LABELS[n.id],
            x=int(placed.nodes[n.id].x),
            y=int(placed.nodes[n.id].y),
            render=_ICON,
            label_side=side[n.id],
        )
        for n in spec.nodes
    ]
    edges = [
        Edge(
            id=pe.spec.id,
            source=pe.spec.source,
            target=pe.spec.target,
            marker=pe.spec.marker,
            exit=pe.exit,
            entry=pe.entry,
            points=tuple((int(x), int(y)) for x, y in pe.points),
        )
        for pe in placed.edges
    ]
    right = max(int(b.right) for b in placed.containers.values())
    bottom = max(int(b.bottom) for b in placed.containers.values())
    return build_diagram(
        diagram_id=spec.diagram_id,
        diagram_name=spec.diagram_name,
        title=spec.title,
        boundaries=boundaries,
        nodes=nodes,
        edges=edges,
        flow_lines=list(spec.flow_lines),
        flow_steps=spec.flow_steps,
        legend_x=placed.legend_x,
        legend_w=placed.legend_w,
        page_w=max(right, placed.legend_x + placed.legend_w) + 60,
        page_h=bottom + 60,
        pinned_ids=(),
    )


def _geo(xml: str):
    page = parse_drawio(xml, path="<t>")[0]
    return build_geometry(page)


def _lint(tmp_path: Path, xml: str, name: str = "01-ls.drawio") -> list[dict[str, object]]:
    path = tmp_path / name
    path.write_text(xml, encoding="utf-8")
    (art,) = parse_artifacts(str(path))
    return list(lint(art)["findings"])


@pytest.mark.parametrize("side", LABEL_SIDES)
def test_side_renders_and_reparses(side: str) -> None:
    geo = _geo(_build(_spec(side)))
    assert {label_side_of_style(geo.node_styles[n]) for n in _LABELS} == {side}


@pytest.mark.parametrize("side", LABEL_SIDES)
def test_parsed_caption_box_matches_side_helper(side: str) -> None:
    geo = _geo(_build(_spec(side)))
    for nid, label in _LABELS.items():
        want = side_caption_box(geo.nodes[nid], label, side)
        got = caption_box(geo, nid)
        assert got is not None
        assert (got.x, got.y, got.w, got.h) == (want.x, want.y, want.w, want.h)


def test_bottom_writes_no_extra_token() -> None:
    xml = _build(_spec("bottom"))
    assert "labelPosition" not in xml.replace("verticalLabelPosition", "")


@pytest.mark.parametrize("side", LABEL_SIDES)
def test_stack_is_overlap_and_padding_clean(side: str, tmp_path: Path) -> None:
    found = _lint(tmp_path, _build(_spec(side)))
    bad = [
        f
        for f in found
        if f["rule"] in ("node-overlap", "container-padding", "container-caption-overflow")
    ]
    assert not bad, bad
    assert not [
        f for f in found if f["severity"] in ("ERROR", "CRITICAL") and f["rule"] != "companion-doc"
    ]


@pytest.mark.parametrize("side", ("top", "right", "left"))
def test_footprint_contains_caption_and_container_encloses_it(side: str) -> None:
    geo = _geo(_build(_spec(side)))
    for nid in _LABELS:
        fp = node_footprint(geo, nid)
        cap = caption_box(geo, nid)
        assert cap is not None
        assert fp.x <= cap.x and fp.y <= cap.y and fp.right >= cap.right and fp.bottom >= cap.bottom
        outer = geo.containers["boundary-region-a"]
        assert outer.x <= fp.x and fp.right <= outer.right and outer.y <= fp.y


@pytest.mark.parametrize("side", ("top", "right", "left"))
def test_relayout_keeps_the_side(side: str) -> None:
    out = relayout_text(_build(_spec(side)))
    geo = _geo(out)
    assert {label_side_of_style(geo.node_styles[n]) for n in _LABELS} == {side}


def test_unknown_side_is_a_spec_error() -> None:
    with pytest.raises(SpecError, match="label_side"):
        layout(_spec("diagonal"), strict=False)


def test_default_spec_layout_is_unchanged_by_explicit_bottom() -> None:
    a = layout(_spec(), strict=False)
    b = layout(
        replace(_spec(), nodes=tuple(replace(n, label_side="bottom") for n in _spec().nodes))
    )
    assert {k: (v.x, v.y) for k, v in a.nodes.items()} == {
        k: (v.x, v.y) for k, v in b.nodes.items()
    }


@settings(max_examples=25, deadline=None, derandomize=False)
@given(sides=st.lists(st.sampled_from(LABEL_SIDES), min_size=4, max_size=4))
def test_layout_is_deterministic(sides: list[str]) -> None:
    spec = _spec()
    spec = replace(
        spec, nodes=tuple(replace(n, label_side=s) for n, s in zip(spec.nodes, sides, strict=True))
    )
    assert _build(spec) == _build(spec)


@settings(max_examples=25, deadline=None)
@given(
    side=st.sampled_from(LABEL_SIDES),
    style=st.sampled_from(
        [
            "",
            "image;html=1;",
            "image;verticalLabelPosition=bottom;verticalAlign=top;align=center;fontSize=12;",
        ]
    ),
)
def test_side_style_round_trip_and_idempotent(side: str, style: str) -> None:
    once = label_side_style(style, side)
    assert label_side_of_style(once) == side
    assert label_side_style(once, side) == once
    keys = [t.split("=")[0] for t in once.split(";") if t]
    for k in ("labelPosition", "verticalLabelPosition", "verticalAlign"):
        assert keys.count(k) <= 1


@settings(max_examples=40, deadline=None)
@given(
    x=st.integers(0, 400),
    y=st.integers(0, 400),
    label=st.text(alphabet="abcdef -", min_size=1, max_size=30),
)
def test_side_caption_geometry(x: int, y: int, label: str) -> None:
    box = Box("n", float(x), float(y), 78.0, 78.0)
    top = side_caption_box(box, label, "top")
    right = side_caption_box(box, label, "right")
    left = side_caption_box(box, label, "left")
    assert top.bottom <= box.y + 1e-9
    assert right.x >= box.right - 1e-9
    assert left.right <= box.x + 1e-9
