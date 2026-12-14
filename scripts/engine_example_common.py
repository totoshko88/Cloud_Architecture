#!/usr/bin/env python3
"""Shared builder for engine-generated single-provider flow examples.

Every example diagram is **engine-generated**: a coordinate-free
:class:`~rule_engine.layout.model.DiagramSpec` is laid out by ``layout()`` and
serialized by ``build_diagram()``, so the geometry (node boxes, container
sizing, edge routing, caption-safe corridors) is the engine's output and is
regenerated whenever the engine changes. A generator supplies only a
:class:`ExampleSkin` — the spec, an icon renderer + label per node, the
per-container captions, the Flow text, and the title.

This generalises :mod:`genai_pipeline_common` (which is bound to the one shared
GenAI spec) to any spec, so ``aws/01`` and ``azure/01`` — previously
hand-authored — are produced the same way as every other example.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rule_engine.diagram_layout import Boundary, Edge, Node, build_diagram  # noqa: E402
from rule_engine.layout.callouts import placed_callouts  # noqa: E402
from rule_engine.layout.model import DiagramSpec  # noqa: E402
from rule_engine.layout_engine import layout  # noqa: E402
from rule_engine.orthogonalise import edge_hygiene_text  # noqa: E402

IconRenderer = Callable[[Node, str], str]
_PAGE_MARGIN = 60

#: Container kind (spec) -> mapping container kind (icon_resolver / provider
#: mapping). ``account`` is the stack Boundary, ``region`` the region level,
#: ``vpc`` the Network Boundary.
_KIND = {"account": "boundary", "region": "region", "vpc": "network_boundary"}


@dataclass(frozen=True)
class ExampleSkin:
    """Everything a provider supplies on top of the coordinate-free spec."""

    spec: DiagramSpec
    renderers: dict[str, IconRenderer]  # spec node id -> icon renderer
    labels: dict[str, str]  # spec node id -> display label
    container_labels: dict[str, str]  # spec container id -> caption
    container_styles: dict[str, str]  # spec container id -> style string
    flow_lines: Sequence[str]
    title: str
    diagram_id: str
    #: Optional presentation skin (1.11.0 WS1). Default None reproduces the
    #: 1.10.12 byte output; a generator may opt into a badge/furniture/edge skin.
    skin: object | None = None


def _edge_from_placed(pe) -> Edge:
    """Build a presentation :class:`Edge` from the engine-routed placed edge.

    1.10.6: there is no override path. The scored solver now minimises the
    declared routing-rule violations before crossings, places unanchored
    regional nodes beside their neighbours, keeps straight edges straight and
    grows a container so a route stays inside it — so every example reaches a
    clean, low-crossing route from ``layout()`` alone, with no hand-pinned
    waypoints (REVIEW.md D24; the 1.10.5 ``edge_overrides`` are gone)."""
    exit_pt, entry_pt = pe.exit, pe.entry
    pts = tuple((int(x), int(y)) for x, y in pe.points)
    return Edge(
        id=pe.spec.id,
        source=pe.spec.source,
        target=pe.spec.target,
        marker=pe.spec.marker,
        dashed=pe.spec.dashed,
        mode=pe.spec.mode,
        control=pe.spec.control,
        exit=exit_pt,
        entry=entry_pt,
        points=pts,
    )


def presented_spec(skin: ExampleSkin) -> DiagramSpec:
    """The skin's spec carrying its real container captions and styles (1.10.6),
    so the layout oracle scores the captions the linter will see."""
    return dataclasses.replace(
        skin.spec,
        container_captions=tuple(sorted(skin.container_labels.items())),
        container_styles=tuple(sorted(skin.container_styles.items())),
    )


def band_groups_of(spec: DiagramSpec) -> list[tuple[str, tuple[str, ...]]]:
    """The spec's captioned band groups as ``build_diagram(band_groups=)`` takes
    them: ``(caption, members)``. ``spec.band_group_captions`` (keyed by the
    caption or by ``bandgroup-<index>``) may override a caption."""
    captions = dict(spec.band_group_captions)
    return [
        (captions.get(f"bandgroup-{i}") or captions.get(cap) or cap, members)
        for i, (cap, members) in enumerate(spec.band_groups)
    ]


def build(skin: ExampleSkin) -> str:
    """Lay out ``skin.spec`` and serialize the full ``.drawio`` XML."""
    placed = layout(presented_spec(skin), strict=True)
    boundaries: list[Boundary] = []
    for c in skin.spec.containers:
        b = placed.containers[c.id]
        boundaries.append(
            Boundary(
                id=f"boundary-{c.id}",
                label=skin.container_labels[c.id],
                x=int(b.x),
                y=int(b.y),
                w=int(b.w),
                h=int(b.h),
                style=skin.container_styles[c.id],
                kind=c.kind,
                markers=tuple(c.markers),
            )
        )
    nodes = [
        Node(
            id=n.id,
            label=skin.labels[n.id],
            x=int(placed.nodes[n.id].x),
            y=int(placed.nodes[n.id].y),
            render=skin.renderers[n.id],
            # FB-FDE-7 / FB-FDE-11: forward what the spec declares so the lint
            # tokens (scope=, external=1) and look-alike role badges are written.
            # Defaults (None / False) emit nothing; a role is kept by
            # build_diagram only when another role of its glyph family shares
            # the canvas.
            scope=n.scope,
            external=bool(n.external),
            role=n.role or None,
            markers=tuple(n.markers),
        )
        for n in skin.spec.nodes
    ]
    edges = [_edge_from_placed(pe) for pe in placed.edges]
    right = max(int(b.right) for b in placed.containers.values())
    bottom = max(int(b.bottom) for b in placed.containers.values())
    return build_diagram(
        diagram_id=skin.diagram_id,
        diagram_name=skin.diagram_id,
        title=skin.title,
        boundaries=boundaries,
        nodes=nodes,
        edges=edges,
        flow_lines=list(skin.flow_lines),
        legend_x=placed.legend_x,
        legend_w=placed.legend_w,
        page_w=max(right, placed.legend_x + placed.legend_w) + _PAGE_MARGIN,
        page_h=bottom + _PAGE_MARGIN,
        skin=skin.skin,
        pinned_ids=(),  # layout()-routed edges, none hand-pinned
        band_groups=band_groups_of(skin.spec),
        band_group_styles=dict(skin.spec.band_group_styles) or None,
        callouts=placed_callouts(placed),
    )


def run_cli(
    skin_factory: Callable[[], ExampleSkin], out: Path, prog: str, argv: Sequence[str] | None = None
) -> int:
    ap = argparse.ArgumentParser(prog=prog)
    ap.add_argument("--stdout", action="store_true")
    ap.add_argument(
        "--check", action="store_true", help="compare with the committed file; write nothing"
    )
    ap.add_argument("--out", default=str(out))
    args = ap.parse_args(argv)
    skin = skin_factory()
    xml = build(skin)
    # Deterministic edge-hygiene (1.10.5 A1/A2/A3): idempotent, so --check and
    # write see the same bytes.
    xml, _ = edge_hygiene_text(xml)
    path = Path(args.out)
    if args.stdout:
        sys.stdout.write(xml)
        return 0
    if args.check:
        if path.exists() and path.read_text(encoding="utf-8") == xml:
            print(f"{prog}: OK — {path} is up to date")
            return 0
        print(f"{prog}: STALE: regenerate {path}", file=sys.stderr)
        return 1
    path.write_text(xml, encoding="utf-8")
    print(f"{prog}: wrote {path} ({len(skin.spec.nodes)} nodes)")
    return 0
