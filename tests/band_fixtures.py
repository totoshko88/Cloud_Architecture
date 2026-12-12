"""Band-group specs for the 1.21.0 band-order tests (written in code, no owner files)."""

from __future__ import annotations

from collections.abc import Sequence

from rule_engine.layout.model import ContainerSpec, DiagramSpec, EdgeSpec, NodeSpec

CONTAINERS = (
    ContainerSpec(id="account", kind="account", region="", parent=None, label_key="account"),
    ContainerSpec(id="region-a", kind="region", region="a", parent="account", label_key="region"),
    ContainerSpec(id="vpc-a", kind="vpc", region="a", parent="region-a", label_key="vpc"),
)

#: ``(caption, ((band_row, (node ids...)), ...))``
GroupDecl = tuple[str, Sequence[tuple[int, Sequence[str]]]]


def band_spec(
    groups: Sequence[GroupDecl],
    pairs: Sequence[tuple[str, str]] = (),
    *,
    ungrouped: Sequence[tuple[int, str]] = (),
    roles: dict[str, str] | None = None,
    **spec_kwargs: object,
) -> DiagramSpec:
    """A north-south figure: one VPC node plus south-band nodes in ``groups``.

    Every group member is a region-direct, regional-scope node on the south band
    at the declared ``band_row``; ``ungrouped`` adds band nodes outside any group.
    """
    roles = roles or {}
    nodes = [
        NodeSpec(
            id="vpce",
            role="vpc_endpoint",
            lane="router",
            region="a",
            slot=0,
            container="vpc-a",
            scope="network",
        )
    ]
    slot = 0
    group_decl = []
    for caption, rows in groups:
        members: list[str] = []
        for band_row, ids in rows:
            for nid in ids:
                nodes.append(
                    NodeSpec(
                        id=nid,
                        role=roles.get(nid, "object_store"),
                        lane="data",
                        region="a",
                        slot=slot,
                        container="region-a",
                        scope="regional",
                        band="south",
                        band_row=band_row,
                    )
                )
                members.append(nid)
                slot += 1
        group_decl.append((caption, tuple(members)))
    for band_row, nid in ungrouped:
        nodes.append(
            NodeSpec(
                id=nid,
                role=roles.get(nid, "object_store"),
                lane="data",
                region="a",
                slot=slot,
                container="region-a",
                scope="regional",
                band="south",
                band_row=band_row,
            )
        )
        slot += 1
    edges = tuple(EdgeSpec(f"e{i}", a, b, str(i)) for i, (a, b) in enumerate(pairs, 1))
    return DiagramSpec(
        diagram_id="band-fixture",
        diagram_name="band-fixture",
        axis="north-south",
        nodes=tuple(nodes),
        edges=edges,
        containers=CONTAINERS,
        flow_lines=("Flow", *(f"{i}. {a} to {b} (HTTPS)" for i, (a, b) in enumerate(pairs, 1))),
        title="aws band-fixture — 111111111111 / us-east-1 | 2026-12-11 | v1",
        band_groups=tuple(group_decl),
        node_labels=tuple(sorted((n.id, n.id) for n in nodes)),
        **spec_kwargs,  # type: ignore[arg-type]
    )
