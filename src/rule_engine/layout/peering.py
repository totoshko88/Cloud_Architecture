"""Peering-as-resource materialization (1.11.0, REVIEW.md G23).

A VPC/VCN peering is two things depending on the diagram.

* On a normal **data-flow** diagram a peering is just how two networks reach
  each other — a relationship, not a thing the reader cares to see as a box. It
  is drawn as a symmetric dashed line (``EdgeSpec.peering=True`` /
  ``diagram_layout.Edge.peering``) and documented in the Flow narrative; the
  peering word no longer prints on the canvas (see
  :func:`rule_engine.diagram_layout.edge_cell`).
* On a **network topology** diagram a peering reads as a **resource**: the
  published AWS network diagrams draw a *VPC Peering Connection* icon sitting
  BETWEEN the two VPCs/accounts, with the two peering legs attaching to it. That
  is the ``vpc_peering`` presentation role.

This module is the pure, deterministic, idempotent spec→spec transform that
turns the first form into the second — but only when a build script opts in by
setting :attr:`DiagramSpec.peering_as_node`. The flag is an **explicit
spec-level switch**, not an inference from the diagram type: ``diagram_type`` is
companion-frontmatter metadata the linter reads and is NOT visible to
:func:`~rule_engine.layout.layout`, so the materialization cannot (and must not)
be driven by inferring network-ness inside ``layout()``.

Contract:

* ``peering_as_node=False`` (the default) → :func:`materialize_peerings` is the
  identity (returns the spec unchanged), so every existing spec is
  byte-identical and no ``vpc_peering`` node is ever invented.
* ``peering_as_node=True`` → for each ``EdgeSpec`` with ``peering=True`` whose
  **both endpoints are nodes**, create ONE ``vpc_peering`` node placed in the
  lane BETWEEN the two endpoints (region-less, container-free), and replace the
  direct peering edge with TWO plain legs (``source → pcx``, ``pcx → target``)
  carrying the original step marker. The direct edge is dropped. The between-lane
  is vertically between the cloud source and the external peer, so both legs flow
  one way (no back-edge), and the pcx is kept OUT of the account envelope by the
  ``vpc_peering``-role exemption in
  :func:`rule_engine.layout.base._assign_nodes_to_leaves` — so it sits "between
  the boundaries, not inside either", even on a DENSE network diagram (several
  peerings from several VPC nodes). Without that exemption a region-less
  cloud-lane node would be wrapped by the account and the VPC box would overlap
  it — the G23 dense-case defect that tripped ``container-padding`` /
  ``container-overlap`` on 08/10. 1.13.0 (task item 8): an endpoint may also be
  a ``vpc`` / ``peer_account`` / ``external_cloud`` CONTAINER id. The pcx then
  joins the external band of the external endpoint (an external node, else the
  first member of an external box), or the between-lane fallback when neither
  side is external; the leg touching the container keeps the container id as
  its endpoint and is routed from the container face by the WS10
  boundary-edge path. A peering on any other container kind (account, region)
  is left unchanged. Leg ``-a`` carries the edge's marker (else ``peering``),
  leg ``-b`` the word ``peering``. Node/edge ordering is preserved
  deterministically, so the transform is a pure function of the spec.
* **Idempotent.** After materialization no ``peering=True`` edge with
  materializable endpoints remains, so running the transform again is a
  no-op — no second ``vpc_peering`` node is created.
"""

from __future__ import annotations

from dataclasses import replace

try:  # package-relative import when used as ``rule_engine.layout.peering``
    from .base import EXTERNAL_LANES, LANE_INDEX, LANES
    from .model import DiagramSpec, EdgeSpec, NodeSpec
except ImportError:  # pragma: no cover - fallback for flat-module execution
    from layout.base import EXTERNAL_LANES, LANE_INDEX, LANES  # type: ignore[no-redef]
    from layout.model import DiagramSpec, EdgeSpec, NodeSpec  # type: ignore[no-redef]

#: Container kinds drawn as disjoint sibling boundaries OUTSIDE the primary cloud
#: account (the neutral grey peer-account / external-cloud box). A peer target
#: that is a member of one of these — or that sits in an external lane — is an
#: EXTERNAL endpoint, and the peering resource joins its band.
_EXTERNAL_CONTAINER_KINDS = frozenset({"external_cloud", "peer_account"})

#: Container kinds a peering may START or END on and still be materialized
#: (1.13.0, task item 8): a VPC, or a peer account / external cloud box. The leg
#: touching the container keeps the container id as its endpoint (the WS10
#: boundary-edge path routes it from the container face).
_PEERING_CONTAINER_KINDS = frozenset({"vpc"}) | _EXTERNAL_CONTAINER_KINDS

#: The on-canvas text of a materialized peering leg that carries no step
#: marker (1.13.0): a plain label, never a numbered badge, so ``edge-label``
#: is satisfied and the numeric-marker passes ignore it.
PEERING_LEG_LABEL = "peering"


#: The presentation role the materialized node resolves to (AWS *VPC Peering
#: Connection* and the per-provider equivalents, already mapped in
#: ``mappings/roles.yaml`` / ``mappings/<provider>-icons.yaml``). A node with
#: this role is a peering RESOURCE sitting between two boundaries; it is kept out
#: of the account envelope by the exemption in
#: :func:`rule_engine.layout.base._assign_nodes_to_leaves`.
_PEERING_ROLE = "vpc_peering"


def peering_label_for(spec: DiagramSpec, pcx_id: str) -> str | None:
    """The short peer-resource caption for a materialized ``vpc_peering`` node.

    Returns the :attr:`EdgeSpec.peering_label` the originating peering edge
    carried (e.g. ``"Atlas peering"``), discoverable by a renderer from the
    PLACED (materialized) spec, or ``None`` when the peering edge declared no
    label — in which case the renderer should fall back to its generic caption.
    ``pcx_id`` is the materialized node id (``"<edge-id>-pcx"``). This is the
    stable accessor the SEP build scripts (08/10) use instead of hard-coding
    ``"VPC Peering"`` (G38, FEAT-003)."""
    return dict(getattr(spec, "peering_labels", ())).get(pcx_id)


def peering_id_for(spec: DiagramSpec, pcx_id: str) -> str | None:
    """The raw ``pcx-…`` connection id for a materialized ``vpc_peering`` node.

    The E-PCX (1.13.0) sibling of :func:`peering_label_for`: returns the
    :attr:`EdgeSpec.peering_id` the originating peering edge carried (e.g.
    ``"pcx-0e257b23d337fda0b"``), so a renderer can draw it on a SECOND
    caption line below the short peer name, or ``None`` when the edge declared
    no id (single-line fallback). ``pcx_id`` is the materialized node id
    (``"<edge-id>-pcx"``)."""
    return dict(getattr(spec, "peering_ids", ())).get(pcx_id)


def _between_lane(source: NodeSpec, target: NodeSpec) -> str:
    """The lane that sits BETWEEN the two endpoints (deterministic).

    The AWS network-diagram shape draws a VPC Peering Connection icon BETWEEN the
    two VPCs/accounts, with a leg to each. On the canonical lane axis the source
    (a VPC workload) and the target (an external peer) sit in different lanes, so
    the peering node goes in the lane at their midpoint — both legs then run from
    one endpoint INTO the peering node and on to the other, each a contract-legal
    forward run (no back-edge piercing a glyph). When both endpoints share a lane
    the peering node joins that lane. A whole-index midpoint keeps the choice a
    stable function of the two declared lanes.
    """
    a = LANE_INDEX[source.lane]
    b = LANE_INDEX[target.lane]
    return LANES[(a + b) // 2]


def _assign_band_slots(
    spec: DiagramSpec,
    insert_at: dict[tuple[str, str, str], list[tuple[int, str]]],
    pcx_for: dict[str, NodeSpec],
) -> tuple[dict[str, int], dict[str, NodeSpec]]:
    """Per-band slot shift for declared nodes and the final slot of each external pcx."""
    band_members: dict[tuple[str, str, str], list[NodeSpec]] = {}
    for n in spec.nodes:
        band_members.setdefault((n.container or "", n.lane, n.region), []).append(n)

    new_slot_of: dict[str, int] = {}
    pcx_final: dict[str, NodeSpec] = {}
    for band, anchors in insert_at.items():
        members = sorted(band_members.get(band, []), key=lambda n: n.slot)
        # Map anchor-slot -> list of pcx edge ids inserted before that slot.
        before: dict[int, list[str]] = {}
        for anchor_slot, eid in sorted(anchors):
            before.setdefault(anchor_slot, []).append(eid)
        cursor = 0
        for m in members:
            for eid in before.get(m.slot, []):
                pcx_final[eid] = replace(pcx_for[eid], slot=cursor)
                cursor += 1
            new_slot_of[m.id] = cursor
            cursor += 1
    return new_slot_of, pcx_final


def _rebuild_nodes(
    spec: DiagramSpec,
    ext_edges: list[EdgeSpec],
    fallback_edges: list[EdgeSpec],
    anchor_of: dict[str, NodeSpec],
    pcx_final: dict[str, NodeSpec],
    new_slot_of: dict[str, int],
) -> list[NodeSpec]:
    """Declared nodes (shifted), each pcx before its anchor, fallback pcx appended."""
    new_nodes: list[NodeSpec] = []
    pcx_before_anchor: dict[str, list[NodeSpec]] = {}
    for e in ext_edges:
        pcx_before_anchor.setdefault(anchor_of[e.id].id, []).append(pcx_final[e.id])
    for n in spec.nodes:
        for pcx in pcx_before_anchor.get(n.id, []):
            new_nodes.append(pcx)
        if n.id in new_slot_of:
            new_nodes.append(replace(n, slot=new_slot_of[n.id]))
        else:
            new_nodes.append(n)
    for e in fallback_edges:
        new_nodes.append(pcx_final[e.id])
    return new_nodes


def _peering_leg_edges(spec: DiagramSpec, to_materialize: list[EdgeSpec]) -> list[EdgeSpec]:
    """Replace each materialized peering edge by its two legs, keeping edge order."""
    materialize_ids = {e.id for e in to_materialize}
    new_edges: list[EdgeSpec] = []
    for e in spec.edges:
        if e.id not in materialize_ids:
            new_edges.append(e)
            continue
        pcx_id = f"{e.id}-pcx"
        # Two plain legs. The peering is now a RESOURCE (the vpc_peering icon),
        # so the legs are ordinary (non-peering) edges; they keep the edge's
        # dashed/kind_hint presentation so a network view can still draw them
        # dashed if it declared so. 1.13.0 (task item 8): every leg is
        # LABELLED (``edge-label``): leg ``-a`` keeps the edge's step marker
        # when it has one, else the plain word ``peering``; leg ``-b`` is
        # ``peering``. The word renders as a plain label, never a badge disc
        # (``diagram_layout._marker_value``), and the numeric-marker passes
        # ignore it. A container endpoint stays the leg's endpoint.
        marker = (e.marker or "").strip()
        new_edges.append(
            replace(
                e,
                id=f"{e.id}-a",
                source=e.source,
                target=pcx_id,
                peering=False,
                marker=marker or PEERING_LEG_LABEL,
            )
        )
        new_edges.append(
            replace(
                e,
                id=f"{e.id}-b",
                source=pcx_id,
                target=e.target,
                peering=False,
                marker=PEERING_LEG_LABEL,
            )
        )
    return new_edges


def materialize_peerings(spec: DiagramSpec) -> DiagramSpec:
    """Return ``spec`` with every node-to-node peering edge turned into a node.

    Pure / deterministic / idempotent — see the module docstring. A no-op (the
    identity) when ``spec.peering_as_node`` is falsy or the spec declares no
    materializable peering edge, so a spec that does not opt in is returned
    unchanged (byte-identical).
    """
    if not getattr(spec, "peering_as_node", False):
        return spec

    node_by_id: dict[str, NodeSpec] = {n.id: n for n in spec.nodes}
    container_kind: dict[str, str] = {c.id: c.kind for c in spec.containers}

    def _is_external(n: NodeSpec) -> bool:
        return (
            n.lane in EXTERNAL_LANES
            or container_kind.get(n.container or "", "") in _EXTERNAL_CONTAINER_KINDS
        )

    # The peering edges we will materialize: peering=True AND each endpoint is
    # a NODE or (1.13.0, task item 8) a vpc / peer_account / external_cloud
    # CONTAINER. A peering on any other container kind stays on the WS10
    # boundary-edge path.
    def _endpoint_ok(eid: str) -> bool:
        return eid in node_by_id or container_kind.get(eid, "") in _PEERING_CONTAINER_KINDS

    to_materialize = [
        e for e in spec.edges if e.peering and _endpoint_ok(e.source) and _endpoint_ok(e.target)
    ]
    if not to_materialize:
        return spec

    def _members(cid: str) -> list[NodeSpec]:
        """Nodes inside container ``cid`` (or a box nested in it), slot order."""
        parent_of = {c.id: c.parent for c in spec.containers}

        def inside(c: str) -> bool:
            seen = set()
            while c and c not in seen:
                if c == cid:
                    return True
                seen.add(c)
                c = parent_of.get(c) or ""
            return False

        return sorted(
            (n for n in spec.nodes if n.container and inside(n.container)),
            key=lambda n: (LANE_INDEX[n.lane], n.slot, n.id),
        )

    def _anchor(e: EdgeSpec):
        """The external NODE whose band takes the pcx, or None (fallback)."""
        for nid in (e.target, e.source):
            n = node_by_id.get(nid)
            if n is not None and _is_external(n):
                return n
        for cid in (e.target, e.source):
            if container_kind.get(cid, "") in _EXTERNAL_CONTAINER_KINDS:
                members = _members(cid)
                if members:
                    return members[0]
        return None

    def _lane_of(eid: str, other: str) -> str:
        n = node_by_id.get(eid)
        if n is not None:
            return n.lane
        members = _members(eid)
        if members:
            return members[0].lane
        o = node_by_id.get(other)
        if o is not None:
            return o.lane
        o_members = _members(other)
        return o_members[0].lane if o_members else LANES[len(LANES) // 2]

    # Split by whether the peer target is EXTERNAL. Almost every real peering is
    # {cloud VPC source → external peer}; for that case the pcx joins the peer's
    # external band (below). The rare {two in-cloud VPCs} peering has no external
    # endpoint — its pcx falls back to the legacy region-less between-lane
    # placement (kept out of the account by the ``vpc_peering`` exemption in
    # ``_assign_nodes_to_leaves``).
    ext_edges = [e for e in to_materialize if _anchor(e) is not None]
    fallback_edges = [e for e in to_materialize if e not in ext_edges]

    # One pcx per materializable peering, keyed by edge id, built in edge order
    # so the result is a pure function of the spec.
    pcx_for: dict[str, NodeSpec] = {}
    # A peering joins ONE cloud VPC to an EXTERNAL peer. The peering RESOURCE is
    # placed in the peer target's own band, in the slot IMMEDIATELY BEFORE that
    # peer (same container / lane / region), so the two legs read cleanly:
    #   source (above) ──▼── pcx ──▶── peer   (drop into pcx, short forward hop)
    # Placing it to the LEFT of its peer (not appended far to the right) is what
    # keeps ``pcx → peer`` a forward left→right hop instead of a back-edge that
    # pierces the peer glyph, and being a MEMBER of the external peer box puts it
    # OUTSIDE the account and every VPC ("between the boundaries, not inside
    # either") — the G23 dense-case contract that a region-less cloud-lane
    # placement cannot satisfy (the lane midpoint of a cloud source and an
    # external target is itself a cloud band the account/VPC box encloses).
    #
    # The peers are renumbered to open a slot for each pcx: within each
    # (container, lane, region) band every declared node at or after an inserted
    # pcx's anchor slot shifts right, and the pcx takes the vacated column. The
    # shift is computed per band in a deterministic pass.
    # The external endpoint that anchors each pcx (the peer target when it is
    # external, else the external source).
    anchor_of: dict[str, NodeSpec] = {}
    insert_at: dict[tuple[str, str, str], list[tuple[int, str]]] = {}
    for e in ext_edges:
        anchor = _anchor(e)
        assert anchor is not None
        anchor_of[e.id] = anchor
        band = (anchor.container or "", anchor.lane, anchor.region)
        insert_at.setdefault(band, []).append((anchor.slot, e.id))
        pcx_for[e.id] = NodeSpec(
            id=f"{e.id}-pcx",
            role=_PEERING_ROLE,
            lane=anchor.lane,
            region=anchor.region,
            slot=anchor.slot,  # provisional; finalised in the shift pass
            container=anchor.container,
        )

    # Deterministic slot assignment per band: walk the declared nodes and the
    # pcx anchors together in slot order, assigning consecutive slots so each
    # pcx sits immediately before the peer it anchors to and no slot collides.
    new_slot_of, pcx_final = _assign_band_slots(spec, insert_at, pcx_for)

    # Fallback pcx (no external endpoint): the legacy region-less between-lane
    # placement, container-free, next free slot in the between band.
    next_between: dict[tuple[str, str], int] = {}
    for n in spec.nodes:
        k = (n.lane, n.region)
        next_between[k] = max(next_between.get(k, -1), n.slot)
    next_between = {k: v + 1 for k, v in next_between.items()}
    for e in fallback_edges:
        lane = LANES[
            (LANE_INDEX[_lane_of(e.source, e.target)] + LANE_INDEX[_lane_of(e.target, e.source)])
            // 2
        ]
        key = (lane, "")
        slot = next_between.get(key, 0)
        next_between[key] = slot + 1
        pcx_final[e.id] = NodeSpec(
            id=f"{e.id}-pcx",
            role=_PEERING_ROLE,
            lane=lane,
            region="",
            slot=slot,
            container=None,
        )

    # Rebuild the node list: declared nodes keep their id/role/etc but take their
    # (possibly shifted) new slot; each external pcx is inserted immediately
    # before its anchor peer (so its leg is a short forward hop); fallback pcx
    # nodes are appended at the end.
    new_nodes = _rebuild_nodes(spec, ext_edges, fallback_edges, anchor_of, pcx_final, new_slot_of)

    # Carry each materialized peering edge's short peer-resource caption so the
    # renderer can discover it by pcx node id (G38, FEAT-003). The pcx node has
    # NodeSpec no label field — its caption comes from the role — so the name a
    # build script must draw ('Atlas peering', etc.) travels on the spec as a
    # {pcx_id: peering_label} mapping, stamped below onto the returned spec and
    # read via ``peering_label_for``. An edge WITHOUT a peering_label contributes
    # no entry (the renderer falls back to its generic caption), so an unlabelled
    # peering stays backward-compatible. Ordering follows the materialized-edge
    # order, so the mapping is a pure function of the spec.
    peering_labels: list[tuple[str, str]] = [
        (f"{e.id}-pcx", e.peering_label) for e in to_materialize if e.peering_label
    ]
    # E-PCX: the raw pcx-id for each materialized peering that carried one,
    # parallel to peering_labels. An edge WITHOUT a peering_id contributes no
    # entry (single-line fallback), so an id-less peering stays byte-identical.
    peering_ids: list[tuple[str, str]] = [
        (f"{e.id}-pcx", e.peering_id) for e in to_materialize if e.peering_id
    ]

    # Build the replacement edge list in the ORIGINAL edge order: a materialized
    # peering edge is replaced in place by its two legs; every other edge is kept
    # verbatim, so determinism and ordering are preserved.
    new_edges = _peering_leg_edges(spec, to_materialize)

    return replace(
        spec,
        nodes=tuple(new_nodes),
        edges=tuple(new_edges),
        peering_labels=tuple(peering_labels),
        peering_ids=tuple(peering_ids),
    )
