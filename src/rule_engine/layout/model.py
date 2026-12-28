"""Coordinate-free declaration model and placed-geometry model types.

This module is the first slice of the ``layout/`` package split (scored-router
release 1.8.0, Phase A, task 1.1). It holds the frozen-dataclass *declaration*
model (:class:`NodeSpec`, :class:`EdgeSpec`, :class:`ContainerSpec`,
:class:`DiagramSpec`) and the *placed-geometry* model (:class:`PlacedEdge`,
:class:`PlacedDiagram`), relocated verbatim from ``layout_engine.py``.

This is a **behavior-preserving mechanical relocation**: every type field, name
and default is identical to its pre-split definition. No logic moved with these
types — placement, contacts, corridors and routers relocate in later tasks.

**Coordinates are the engine's output, never its input.** The declaration
dataclasses deliberately carry *no* ``x``/``y``/``w``/``h``/``exit``/``entry``/
``points`` fields, so a coordinate cannot be expressed in a declaration
(Req 1.4). The placed model (:class:`PlacedEdge`/:class:`PlacedDiagram`) is the
engine's output and *does* carry geometry.
"""

from __future__ import annotations

from dataclasses import dataclass

try:  # package-relative import when used as ``rule_engine.layout.model``
    from ..geometry import Box
except ImportError:  # pragma: no cover - fallback for flat-module execution
    from geometry import Box  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Contact / Point primitives
# ---------------------------------------------------------------------------

#: A contact point is a unit-square fraction on a node face: ``(fx, fy)`` where
#: ``fx`` grows to the right and ``fy`` grows downward (draw.io convention).
Contact = tuple[float, float]

#: A waypoint is an absolute ``(x, y)`` model coordinate on a corridor line.
Point = tuple[float, float]


# ---------------------------------------------------------------------------
# Declaration data model (Req 1) — coordinate-free, frozen
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NodeSpec:
    """A node declaration: role + lane + region + slot only (Req 1.1).

    No ``x``/``y``: placement is derived by the engine from ``(lane, region,
    slot, sub)`` and the canonical constants.
    """

    id: str
    role: str  # resolves to an icon via the provider skin / icon-index
    lane: str  # one of the eight canonical lanes (see LANES)
    region: str  # "a" | "b" | "" (account-level, e.g. an edge row)
    slot: int  # 0-indexed position within (lane, region)
    sub: int = 0  # optional secondary offset for a sub-row (api / monitoring)
    #: Optional **declared** container membership — the id of the leaf container
    #: this node belongs to (an ``az`` box, or a region ``vpc`` for a service-row
    #: node that sits in the VPC directly rather than any AZ). This is
    #: coordinate-free: it names a container, never geometry. When set, the
    #: node's container membership is authoritative (used by
    #: :func:`_assign_nodes_to_leaves`); when ``None`` the engine falls back to
    #: the geometric tier-band partition (preserving synthetic-spec behavior).
    #: Validated by :func:`_validate_spec` to name a real, region-matching leaf
    #: container.
    container: str | None = None
    #: Optional **overlay marker** term from the Overlay Vocabulary
    #: (diagram-standards), e.g. ``"standby"``. An overlay-marked node declares
    #: why it is drawn the way it is; in particular a ``standby`` passive peer is
    #: exempt from ``node-connectivity`` because the marker — double-encoded as a
    #: dashed outline, a label token, and a Legend entry — states that it mirrors
    #: an active peer with its edges omitted for clarity. Coordinate-free: it
    #: names a vocabulary term, never geometry.
    overlay: str | None = None
    #: Optional **per-node scope override** (Theme 14). Normally a node's
    #: network/regional/global scope comes from its role (:data:`ROLE_SCOPE`),
    #: and a ``regional`` role (e.g. ``serverless_fn``) may not sit inside a
    #: VPC/AZ. A genuinely VPC-attached function (subnet ENIs) is the honest
    #: exception: set ``scope="network"`` on that one node and it may be declared
    #: inside the Network Boundary, without changing the role's default for every
    #: other diagram. One of ``"network"`` / ``"regional"`` / ``"global"``;
    #: ``None`` means "use the role default". Coordinate-free.
    scope: str | None = None
    #: 1.10.12 (WS4): an **explicit slot pin**. By default a node's ``slot`` is
    #: the author's *seed* order: the automatic flow-aware ordering
    #: (:mod:`rule_engine.layout.ordering`) may permute the slots of the nodes
    #: in one lane/band to remove back-edges and crossings. ``pinned=True``
    #: keeps this node at its declared slot. A node with a non-zero ``sub`` is
    #: treated as pinned too (a sub-row nudge is tuned against its slot), and the
    #: ordering never changes ``sub``. Coordinate-free: it fixes an index, never
    #: a coordinate.
    pinned: bool = False
    #: Optional **foreign-profile override** (1.11.0 WS3). Names a provider
    #: profile whose icon/style this node resolves against, instead of the
    #: diagram's primary provider — so a Kubernetes workload can render in k8s
    #: blue inside an AWS diagram. Coordinate-free: it names a profile, never a
    #: coordinate. ``None`` (default) → the diagram's primary provider, so every
    #: existing spec is byte-identical.
    provider: str | None = None
    #: 1.11.0 ITEM B (SEP audit E-02/E-03, correction R2-2): an explicit
    #: **external** flag. When ``True`` the node is forced OUTSIDE every cloud
    #: boundary — parented to the root layer / a disjoint external sibling
    #: boundary, never the account / region / VPC — **regardless of any declared
    #: ``container``** (a cloud container on an ``external=True`` node is IGNORED
    #: for placement; see :func:`rule_engine.layout.base._assign_nodes_to_leaves`).
    #: It also emits an ``external=1`` style token (via
    #: ``diagram_layout.overlay_suffix``) that the ``scope-placement`` lint reads
    #: for its external-in-account case (FEAT-001). Coordinate-free: it names a
    #: placement class, never geometry. ``False`` (default) is byte-identical to
    #: every pre-ITEM-B spec.
    external: bool = False
    #: 1.13.0 (regional-band): opt-in HORIZONTAL band placement for a
    #: region-direct node. When set to ``"south"`` the node is laid out in a
    #: horizontal row BELOW the VPC's bottom edge and inside the Region box
    #: (ordered left→right by :attr:`band_row` then ``slot``, wrapping to a new
    #: row when the band is wider than the Region), instead of being routed
    #: through the vertical ``_REGIONAL_COLS`` column logic. ``"account-south"``
    #: places the band BELOW the Region inside the Account (used for a CI/CD
    #: strip). ``"north"`` places the band ABOVE the VPC but still INSIDE the
    #: Region (the edge / entry tiers). ``"account-north"`` (1.13.0, feedback F)
    #: places the band ABOVE the Region box and inside the Account — a TRUE
    #: account-level global EDGE band (CloudFront / WAF / Route 53 at the cloud
    #: edge, outside the Region), reserved above the Region regardless of which
    #: external actor / on-premises lanes are occupied (the fix for the
    #: ``global-in-region`` case). ``None`` (default) keeps the pre-1.13.0
    #: columnar placement, so every shipped golden is byte-identical. Only
    #: meaningful on a region-direct node of a North–South diagram; ignored
    #: otherwise. Coordinate-free: it names a placement class, never geometry.
    band: str | None = None
    #: 1.13.0 (regional-band): the 0-indexed band ROW a ``band``-placed node
    #: sits on before wrapping (its ``slot`` orders it left→right within the
    #: row). ``0`` (default) ⇒ the first band row. Coordinate-free: it names a
    #: row index within the band, never geometry.
    band_row: int = 0
    #: 1.13.0 (L2): optional **external-fan exit-face hint** for a node sitting
    #: at a container's edge (a Syndicate Server at the VPC top-right, a Lambda
    #: whose reply crosses to a bottom-left external store). The directional
    #: contract exits every edge from the source's RIGHT (or bottom, for a
    #: mostly-below target), which rakes a boundary-corner node's external fan
    #: back ACROSS the account to reach bands drawn at the top / left of the
    #: canvas (``knee-through`` / ``edge-crossing-excess`` → BLOCKED). This hint
    #: forces the exit face for the node's edges WHOSE TARGET IS EXTERNAL (outside
    #: every cloud boundary): ``"up"`` → top-centre, ``"left"`` → left-centre,
    #: ``"right"`` → right-centre (the contract default, a no-op). An edge to an
    #: in-cloud target is UNAFFECTED, and ``None`` (default) is byte-identical to
    #: every pre-1.13.0 spec. Coordinate-free: it names a face, never geometry.
    exit_face: str | None = None
    #: 1.22.0 (FB-41/57/63): opt-in step or tier markers drawn on the node's
    #: corner (``diagram_layout.Node.markers``). Coordinate-free; ``()``
    #: (default) is byte-identical to every pre-1.22.0 spec.
    markers: tuple[str, ...] = ()
    #: 1.22.0 (FB-HM6-3, opt-in): which side of the account an ``external``
    #: node is drawn on in a north-south diagram: ``"N"`` (a row above, the
    #: ``actors`` lane), ``"S"`` (a row below the account, the ``on-premises``
    #: lane, always cleared below the account) or ``"E"`` (a column right of
    #: the account, stacked by ``slot``). ``layout()`` sets the lane for ``N`` /
    #: ``S`` / ``E`` itself, so the declared ``lane`` is replaced. Needs
    #: ``external=True``. ``None`` (default) keeps the lane as declared and is
    #: byte-identical. Not a coordinate.
    external_side: str | None = None
    #: 1.23.0 (FB-49, FB-80, FB-110; opt-in): which side of the icon the caption
    #: is drawn on, ``"bottom"`` (default, byte-identical), ``"top"``,
    #: ``"right"`` or ``"left"``. The footprint, container sizing and the lint
    #: caption box follow it. Limits: a ``top`` caption strikes the entry face,
    #: a ``right`` / ``left`` caption widens the footprint into the neighbouring
    #: column (the slot grid is not widened). ``"auto"`` (1.24.0, opt-in) lets
    #: ``build_diagram`` pick the side from the contact faces
    #: (``resolve_auto_label_sides``); layout sizes it as ``bottom``, and the
    #: chosen side is kept only where its caption fits the node's container.
    #: Not a coordinate.
    label_side: str = "bottom"
    #: 1.25.0 (FB-HM6-1, opt-in): names a declared supporting cluster
    #: (``[A-Za-z0-9_]+``). A component of the drawn graph whose nodes all
    #: declare a cluster is a deliberate separate panel, so ``graph-islands``
    #: stays silent for it; an undeclared island still fires. ``None`` (default)
    #: is byte-identical. Not a coordinate.
    cluster: str | None = None


@dataclass(frozen=True)
class EdgeSpec:
    """An edge declaration: source/target/marker only (Req 1.2).

    No ``exit``/``entry``/``points``: contact points and waypoints are the
    engine's output. The edge *class* is derived from the source/target lane +
    region relationship; ``kind_hint`` is an optional override, not a coordinate.
    """

    id: str
    source: str
    target: str
    marker: str
    dashed: bool = False
    kind_hint: str | None = None
    #: 1.22.0: opt-in edge mode (``pull`` / ``return`` / ``loop``) and dotted
    #: control style, carried to ``diagram_layout.Edge`` by ``rule-engine-draw``.
    mode: str = ""
    control: bool = False
    #: Theme 16 (1.10.10): a network-level PEERING relationship (VPC/VCN peering,
    #: a cross-cloud peering link) rather than a directional data-flow step. The
    #: skin renders it as a symmetric dashed line with no arrowhead on either end
    #: (see ``diagram_layout.Edge.peering`` / ``edge_cell``) and, since 1.11.0
    #: (G23), with NO on-canvas word. Presentation only — the engine routes it
    #: exactly like any other edge; not a coordinate. On a network topology view
    #: a build script sets :attr:`DiagramSpec.peering_as_node` to materialize
    #: each node-to-node peering into a ``vpc_peering`` resource node instead
    #: (:func:`rule_engine.layout.peering.materialize_peerings`).
    peering: bool = False
    #: 1.11.0 G38 (FEAT-003): the short PEER-RESOURCE name a materialized
    #: ``vpc_peering`` resource node carries as its caption when
    #: :attr:`DiagramSpec.peering_as_node` turns this ``peering=True`` edge into a
    #: node (:func:`rule_engine.layout.peering.materialize_peerings`). It MUST be
    #: the peer resource's short name (e.g. ``"Atlas peering"`` /
    #: ``"CMTR-SRE peering"``), NOT the raw ``pcx-…`` id — a pcx-id is too long
    #: and would trip ``node-label-length``; the pcx-id + CIDR stay in the Flow
    #: legend. ``None`` (default) ⇒ the renderer falls back to the generic
    #: caption, so every existing spec is byte-identical. Presentation only: it
    #: names a caption, never a coordinate; ignored entirely when
    #: ``peering_as_node`` is off (the edge is drawn as a bare peering line).
    peering_label: str | None = None
    #: 1.13.0 E-PCX: the raw ``pcx-…`` connection id surfaced on a SECOND
    #: caption line of the materialized ``vpc_peering`` resource node (line 1
    #: is :attr:`peering_label`, e.g. ``"Atlas peering"``; line 2 is this
    #: id, e.g. ``"pcx-0e257b23d337fda0b"``). The two short lines keep the
    #: node under ``node-label-length`` where a single line carrying the
    #: ~21-char pcx-id would trip it. ``None`` (default) ⇒ no second line, so
    #: a peering with no id stays single-line and byte-identical. Ignored when
    #: ``peering_as_node`` is off (the edge is a bare peering line). Surfaced
    #: on the placed spec via :attr:`DiagramSpec.peering_ids` /
    #: :func:`rule_engine.layout.peering.peering_id_for`.
    peering_id: str | None = None
    #: Engine-derived (never authored): ``True`` when both endpoints belong to
    #: the same non-empty region, ``False`` for two different regions, ``None``
    #: when unknown. Set by ``layout()`` from the node declarations so the
    #: geometric classifier never calls an in-region hop ``cross-region`` just
    #: because it is long (1.10.3). Not a coordinate.
    same_region: bool | None = None
    #: 1.23.0 (FB-21, 37, 43, 84, 105; opt-in): id of a TRUNK group. Edges with
    #: one id and one shared endpoint (same source: fan-out; same target: fan-in)
    #: are drawn as one bus by :mod:`rule_engine.layout.trunk`, after the normal
    #: layout. Carried to ``diagram_layout.Edge.trunk``. ``[A-Za-z0-9_]+``; ``""``
    #: (default) is byte-identical. Not a coordinate.
    trunk: str = ""


@dataclass(frozen=True)
class ContainerSpec:
    """A container declaration: kind + region + nesting only (Req 1.3).

    No ``x``/``y``/``w``/``h``: the engine sizes each container around its
    children's footprints.
    """

    id: str
    kind: str  # "account" | "region" | "vpc" | "az"
    region: str
    parent: str | None  # nesting: az.parent = vpc, vpc.parent = account
    label_key: str  # the skin fills the concrete label
    #: Optional **foreign-profile override** (1.11.0 WS3). Names a provider
    #: profile whose container style this box resolves against, so a Kubernetes
    #: deployment block can render as a k8s-blue boundary nested inside an AWS
    #: VPC. Coordinate-free. ``None`` (default) → the diagram's primary provider,
    #: so every existing spec is byte-identical.
    provider: str | None = None
    #: Opt this peer container into **till-content** sizing (1.13.0 L6). By
    #: default a peer container (an AZ or VPC with a region-sibling of the same
    #: kind) is widened by ``_equalize_peer_widths`` to the WIDER peer's size so
    #: the pair reads as one mirror-symmetric stack. When its content is far
    #: narrower than its sibling's (an asymmetric SEP account: one AZ holds a
    #: wide service row, the other a single node) that widening leaves hundreds
    #: of px of dead-space (``container-dead-space``). ``fit_content=True`` keeps
    #: this box sized to its OWN content + padding instead, and excludes it from
    #: setting the pair target — so the sibling is not dragged wider either.
    #: ``False`` (default) keeps the equalized, mirror-symmetric behaviour, so
    #: every existing spec is byte-identical.
    fit_content: bool = False
    #: 1.22.0 (FB-31/41): opt-in markers drawn on the box's top-right corner
    #: (``diagram_layout.Boundary.markers``). ``()`` (default) is byte-identical.
    markers: tuple[str, ...] = ()


@dataclass(frozen=True)
class CalloutSpec:
    """A coordinate-free note (1.21.0, FB-FDE-12): ``text`` explains the node or
    container ``anchor``; ``side`` is where it sits: ``"right"`` (the
    right-margin column, default) or ``"below"`` (1.23.0: centred under the
    anchor, see :mod:`rule_engine.layout.callouts`). ``obstacle=True`` (1.23.0,
    opt-in) makes the box a routing obstacle: the finishing passes keep every
    edge off it (``edge-crosses-legend``-style halo)."""

    id: str
    text: str
    anchor: str
    side: str = "right"
    obstacle: bool = False


@dataclass(frozen=True)
class DiagramSpec:
    """A whole coordinate-free diagram declaration."""

    diagram_id: str
    diagram_name: str
    axis: str  # "north-south" | "left-right"
    nodes: tuple[NodeSpec, ...]
    edges: tuple[EdgeSpec, ...]
    containers: tuple[ContainerSpec, ...]
    flow_lines: tuple[str, ...]
    title: str
    #: Compact the primary axis for a small flow diagram: place the *occupied*
    #: lanes at **consecutive** steps rather than at their absolute lane index,
    #: so a ``lb → app → db`` chain reads as three adjacent rows with no empty
    #: tier bands between them (the hand-drawn summary composition). Off by
    #: default so the landscape and every synthetic spec keep absolute-lane
    #: placement byte-unchanged. Only affects **non-banded** nodes (a compact
    #: flow declares no az/vpc container membership).
    compact: bool = False
    #: Optional presentation of each container — ``(container_id, caption)`` and
    #: ``(container_id, draw.io style)`` pairs the skin will draw (1.10.6). Not
    #: geometry: the engine never reads a coordinate from them. They let the
    #: layout oracle and the scored solver judge the diagram the linter will see —
    #: a caption is sized from its real text and drawn where its real style puts
    #: it, so ``edge-crosses-container-label`` is scored during layout instead of
    #: discovered afterwards. Absent → the oracle's stub caption (the id) and
    #: stub style, exactly as before.
    container_captions: tuple[tuple[str, str], ...] = ()
    container_styles: tuple[tuple[str, str], ...] = ()
    #: Reserve a corridor lane below the caption strip of every container whose
    #: first row is entered from the side (``layout.base._top_lane_containers``,
    #: 1.10.6). Off in a declaration; the scored placement loop tries it as the
    #: ``caption-lane`` move and keeps it only when the finished diagram scores
    #: better — it removes a caption crossing on one diagram and adds crossings on
    #: another, so it is a measured choice, not a rule. Not a coordinate.
    caption_lanes: bool = False
    #: Optional ``(node_id, display label)`` pairs (1.10.7). Presentation only,
    #: like ``container_captions``: the engine reads nothing from them but the
    #: caption WIDTH, so the right-margin Flow/Legend clears a wide caption
    #: (``layout.repair.place_legend_for``). Not a coordinate.
    #:
    #: Who must set it: any caller that builds a ``DiagramSpec`` itself — by
    #: hand, or through private builder APIs such as ``_boundaries_from`` /
    #: ``_edges_from``. ``rule-engine-draw`` (``draw_cli.build_drawio``) already
    #: does. Absent → each caption is taken as icon-wide, so ``placed.legend_x``
    #: can land over a wide caption on a node right of the account and lint
    #: reports ``legend-placement`` ``overlaps-node-<id>`` (ERROR). Pass the same
    #: text given to ``diagram_layout.Node(label=…)``, e.g.
    #: ``node_labels=tuple({"users": "Quick users"}.items())``.
    node_labels: tuple[tuple[str, str], ...] = ()
    #: 1.22.0: ``(group node id, member identities)`` of a grouped summary
    #: (``rule-engine-draw --type summary`` over more than 12 resources), so the
    #: companion can list what each group stands for. Presentation only: layout
    #: reads nothing from it. ``()`` for every other spec.
    group_members: tuple[tuple[str, tuple[str, ...]], ...] = ()
    #: Optional **per-spec grid-spacing override** (Theme 36). The lane/slot grid
    #: steps are canonical module constants — ``COL_STEP`` (220) along the
    #: secondary axis, ``ROW_STEP`` (160) along the primary, ``SUB_STEP`` (80) for
    #: a node's ``sub`` sub-row. For the densest fans those fixed steps force
    #: residual ``edge-crossing-excess`` warnings; the coordinate-free way to
    #: "spread the services wider" is to widen the grid itself.
    #:
    #: ``None`` (the default on every field) ⇒ use the canonical constant, so
    #: every existing spec and shipped golden lays out **byte-identically**. A
    #: provided value must be a whole :data:`~rule_engine.diagram_layout.GRID`
    #: multiple **≥ the canonical constant** — the engine only ever spreads
    #: *wider* than the canonical grid, never tighter (a tighter step collides
    #: icons and breaks ``check_grid_alignment``). Validated once at the
    #: :func:`~rule_engine.layout.layout` entry by
    #: :func:`~rule_engine.layout.base.resolve_spacing`, which raises
    #: :class:`ValueError` on a non-multiple or below-floor value. Not a
    #: coordinate: it names a *step size*, never an ``x``/``y``.
    col_step: int | None = None
    row_step: int | None = None
    sub_step: int | None = None
    #: 1.10.12 (WS4): automatic flow-aware ordering. ``"auto"`` (the default)
    #: lets :func:`~rule_engine.layout.layout` reorder the *unpinned* slots of
    #: each lane/band by neighbour barycentre, re-lane a left→right sink that
    #: sits before its producer, and choose ``vpc_side``, keeping the result only
    #: when the finished diagram has fewer back-edges, or as many back-edges and
    #: fewer crossings, than the declared order. ``"manual"`` opts out entirely:
    #: the declared slots are laid out as written. A *dense* diagram (G21: at or
    #: above :data:`~rule_engine.layout.ordering.FINISH_NODE_BUDGET` nodes, or a
    #: base geometry with too many own-caption cuts / overloaded faces) takes a
    #: size-scoped fast path under ``"auto"``: it keeps the declared order
    #: without the costly per-candidate finishing measurement, so ``layout()``
    #: returns promptly on a large landscape instead of hanging. Not a
    #: coordinate.
    order: str = "auto"
    #: 1.10.12 (WS4): which side of a region's regional column its Network
    #: Boundary (VPC) block stands on (North–South specs with a ``region``
    #: container). ``"left"`` is the pre-1.10.12 placement (VPC left, regional
    #: column right); ``"right"`` puts the regional column first, so a flow that
    #: runs from regional services into the VPC (API Gateway → RDS) reads left to
    #: right. ``"auto"`` (default) means ``"left"`` unless the automatic ordering
    #: finds that ``"right"`` removes back-edges.
    #:
    #: 1.13.0 (L1): ``"right-keep-regional-left"`` is ``"right"`` for a region
    #: whose regional services span MORE than one column. Plain ``"right"``
    #: inserts the VPC block right after the feeder column and pushes every
    #: regional column beyond the feeder past the block, splitting a multi-column
    #: compute spine around the VPC box (an ``edge-routing`` /
    #: ``container-padding`` / ``edge-crossing-excess`` ERROR on a dense SEP
    #: account). This value anchors the VPC block to the right of the region's
    #: RIGHTMOST column instead, so the inner AND outer regional columns stay
    #: together left of the VPC block and the spine is not split. Not a
    #: coordinate.
    vpc_side: str = "auto"
    #: 1.11.0 WS2: optional **logical groups** for a flow diagram — a tuple of
    #: ``(label, (member_node_id, ...))`` pairs. Each draws one light-grey box
    #: enclosing its named members plus a caption band, WITHOUT moving any member
    #: node (presentation only — the engine reads no coordinate from it). Never
    #: inferred: a group exists only when a spec declares it. ``()`` (default) ⇒
    #: no group boxes, byte-identical to 1.10.12. The semi-automatic authoring
    #: flow proposes a draft list the owner confirms before it is written here.
    flow_groups: tuple[tuple[str, tuple[str, ...]], ...] = ()
    #: 1.11.0 WS2: where the numbered step descriptions render —
    #: ``"box"`` (default) the in-canvas Flow box (1.10.12 behaviour),
    #: ``"document"`` the companion ``.diagram.md`` only (no in-canvas box),
    #: ``"panel"`` a full-height furniture strip. ``"box"`` ⇒ byte-identical.
    flow_steps: str = "box"
    #: 1.11.0 G23: materialize every ``EdgeSpec.peering=True`` relationship as a
    #: first-class ``vpc_peering`` **resource node** between its two endpoints,
    #: instead of drawing a bare peering line (the Theme-16 edge). A network
    #: topology diagram reads a VPC/VCN peering as a *resource* — an AWS *VPC
    #: Peering Connection* icon (and the per-provider equivalents) sitting
    #: BETWEEN the two VPCs/accounts, with the two peering legs attaching to it —
    #: matching the published AWS network diagrams. Normal data-flow diagrams
    #: keep ``False`` and document a peering in the Flow narrative only.
    #:
    #: This is an **explicit spec-level switch**, not an inference from the
    #: diagram type: ``diagram_type`` is companion-frontmatter metadata the
    #: linter reads (``diagram_profiles.TypeProfile``) and is not visible to
    #: :func:`~rule_engine.layout.layout`, so a build script that wants a network
    #: topology view opts in by setting this flag. The transform itself is the
    #: pure, deterministic, idempotent
    #: :func:`~rule_engine.layout.peering.materialize_peerings`, wired into
    #: ``layout()`` after validation and before placement and guarded by this
    #: flag — so ``False`` (the default) leaves every existing spec BYTE-IDENTICAL
    #: and never materializes a node. Coordinate-free: it names a presentation
    #: choice, never an ``x``/``y``.
    peering_as_node: bool = False
    #: 1.11.0 G38 (FEAT-003): engine-derived (never authored) ``(pcx_node_id,
    #: peering_label)`` pairs, stamped by
    #: :func:`rule_engine.layout.peering.materialize_peerings` so a renderer can
    #: discover the short peer-resource caption for each materialized
    #: ``vpc_peering`` node. The key is the pcx node id (``"<edge-id>-pcx"``) and
    #: the value is the originating :attr:`EdgeSpec.peering_label`; an edge that
    #: carried no ``peering_label`` contributes no pair. A build script reads this
    #: from the placed spec (``placed.spec.peering_labels``, or the accessor
    #: :func:`rule_engine.layout.peering.peering_label_for`) to caption each pcx
    #: node. ``()`` (default) on an un-materialized spec, so every existing spec
    #: is byte-identical. Presentation only — never a coordinate.
    peering_labels: tuple[tuple[str, str], ...] = ()
    #: 1.13.0 E-PCX: engine-derived (never authored) ``(pcx_node_id,
    #: peering_id)`` pairs, stamped by
    #: :func:`rule_engine.layout.peering.materialize_peerings` parallel to
    #: :attr:`peering_labels`, so a renderer can put the raw ``pcx-…`` id on a
    #: second caption line. The key is the pcx node id (``"<edge-id>-pcx"``);
    #: an edge that carried no :attr:`EdgeSpec.peering_id` contributes no pair
    #: (single-line fallback). Read via
    #: :func:`rule_engine.layout.peering.peering_id_for`. ``()`` (default) on
    #: an un-materialized spec, so every existing spec is byte-identical.
    peering_ids: tuple[tuple[str, str], ...] = ()
    #: 1.13.0 (regional-band): optional CAPTIONED GROUP CONTAINERS for the
    #: horizontal regional band — a tuple of ``(caption, (member_node_id, ...))``
    #: pairs. Each draws one boundary box enclosing its named band members, sized
    #: to the member bounding box PLUS room for the full caption (never
    #: truncated), using the caller-supplied style. Unlike :attr:`flow_groups`
    #: (a decorative box behind columnar nodes whose caption truncates to the
    #: member bbox width), a band group reserves horizontal room for its whole
    #: caption, because a south band lays its members out in a wide row. Never
    #: inferred: a group exists only when a spec declares it. ``()`` (default) ⇒
    #: no band-group boxes, byte-identical to 1.12.0. Presentation only — the
    #: engine reads no coordinate from it. The ``(group_id, caption)`` and
    #: ``(group_id, style)`` presentation pairs are carried in
    #: :attr:`band_group_captions` / :attr:`band_group_styles`.
    band_groups: tuple[tuple[str, tuple[str, ...]], ...] = ()
    band_group_captions: tuple[tuple[str, str], ...] = ()
    band_group_styles: tuple[tuple[str, str], ...] = ()
    #: 1.21.0 (consolidated item 2b): how the ORDER of the south-band groups is
    #: chosen. ``"declared"`` (default) stacks the groups by their ``band_row``
    #: values, exactly as written. ``"auto"`` searches the permutations of the
    #: groups (:mod:`rule_engine.layout.band_order`): every permutation ranked by
    #: the straight-line proxy, the best :attr:`band_order_top_k` laid out in
    #: full, the one with the fewest errors then crossings kept. It costs
    #: ``band_order_top_k`` full layouts, so it is opt-in; the choice is reported
    #: in :attr:`PlacedDiagram.order_report` and frozen by ``PlacedDiagram.spec``.
    #: ``layout(band_order=...)`` overrides it. Not a coordinate.
    band_order: str = "declared"
    #: Candidates laid out in full by ``band_order="auto"`` (best proxy first).
    band_order_top_k: int = 2
    #: Permutations ranked by ``band_order="auto"`` before the deterministic
    #: hill climb takes over (``7! = 5040`` covers seven groups).
    band_order_cap: int = 5040
    #: 1.21.0 (FB-FDE-9, opt-in): the left→right COLUMN order of members inside a
    #: band group, as ``(group_id, (node_id, ...))`` pairs with the ids of
    #: :attr:`band_groups`. Within one ``band_row`` of that group the listed
    #: members come first in the listed order; members it omits follow in
    #: ``slot`` order. It never moves a node to another row or group, and
    #: ``band_order="auto"`` leaves it untouched (the search changes only
    #: ``band_row``). ``()`` (default) keeps the ``slot`` order. Not a coordinate.
    band_columns: tuple[tuple[str, tuple[str, ...]], ...] = ()
    #: 1.21.0 (FB-FDE-12, opt-in): coordinate-free notes. Each
    #: :class:`CalloutSpec` names the node or container it explains; layout puts
    #: it in a right-margin column (:mod:`rule_engine.layout.callouts`) and
    #: ``placed_callouts(placed)`` yields the cells for ``build_diagram``. ``()``
    #: (default) is byte-identical.
    callouts: tuple[CalloutSpec, ...] = ()
    #: 1.22.0 (FB-21/47/84, opt-in): contacts one node face may carry. ``3``
    #: (default) is the long-standing cap: a fourth contact spills onto the
    #: adjacent face or raises. A larger value (4 or 5) keeps the surplus on the
    #: face at evenly spaced bands (>= 0.2 apart) and, in a non-strict layout,
    #: reports every face above 3 as ``over-connected:<node>:<face>`` in
    #: ``layout_warnings``. ``exit-thirds`` still warns on the lint side. Not a
    #: coordinate.
    face_capacity: int = 3
    #: 1.24.0 (FB-HM-7, default since 1.25.0): ``True`` moves a long horizontal leg that runs
    #: through a container holding neither endpoint (``edge-crosses-container``,
    #: for example a cross-region lane through the passive VPC) to a lane above
    #: or below that container, on the settled geometry
    #: (:mod:`rule_engine.layout.skirt`). Kept only when the oracle stays clean
    #: and ``route_cost`` strictly drops. ``False`` opts out and is byte-identical to 1.24.0.
    #: Not a coordinate.
    skirt_foreign: bool = True
    #: 1.22.0 (opt-in): how a south band wraps its rows. ``"fixed"`` (default)
    #: keeps the 220px column and the column budget of the VPC. ``"caption"``
    #: widens the column pitch to the widest caption in the band (from
    #: :attr:`node_labels`, 7.0px/char plus one pad each side) and wraps after as
    #: many such columns as fit the same pixel budget, so a long name no longer
    #: runs under its neighbour. Not a coordinate.
    band_wrap: str = "fixed"
    #: 1.23.0 (FB-HM-11, opt-in): the gap between a North-South external actor
    #: row and the account below it. ``"fixed"`` (default) keeps the lane-index
    #: spacing, which leaves an empty band when the lanes between ``actors`` and
    #: the first in-account lane are unoccupied. ``"tight"`` moves the account
    #: (and everything inside it) up to two pads below the actors' captions;
    #: only when every actor-row node is ``external`` and every other node and
    #: container sits inside the account. Not a coordinate.
    actor_gap: str = "fixed"
    #: 1.26.0 (opt-in): lay the south-band GROUPS out in this many side-by-side
    #: columns (1 default = one stack, byte-identical). The groups, in their row
    #: order, are split into contiguous runs of the least tallest maximum, so a
    #: tall stack becomes a wider, shorter figure and the reading order is kept
    #: (column 1 top to bottom, then column 2). Each column is as wide as the
    #: band's row budget. Not a coordinate. shortcut: auto mode is a follow-up.
    band_group_columns: int = 1


# ---------------------------------------------------------------------------
# Placed-geometry model — the engine's output
# ---------------------------------------------------------------------------


@dataclass
class PlacedEdge:
    """One fully-placed edge: its spec plus the engine's emitted geometry.

    ``exit``/``entry`` are the contact points the ladder chose and ``points`` the
    corridor-aligned waypoints the router emitted — exactly the fields
    :class:`diagram_layout.Edge` consumes, so a ``PlacedEdge`` serializes with no
    further geometry work (Req 1.2: geometry is the engine's output)."""

    spec: EdgeSpec
    exit: Contact
    entry: Contact
    points: list[Point]


@dataclass
class PlacedDiagram:
    """A fully-placed diagram, ready to hand to ``build_diagram`` (design.md §9).

    Holds the placed node boxes, the sized container boxes, the routed edges, and
    the right-margin ``legend_x``/``legend_w`` — everything ``build_diagram``
    needs, and everything the oracle adapter re-parses. The declaration
    (``spec``) is retained so a repair can re-run a pipeline step (e.g. re-centre
    a region's block) deterministically."""

    spec: DiagramSpec
    nodes: dict[str, Box]
    containers: dict[str, Box]
    edges: list[PlacedEdge]
    legend_x: int
    legend_w: int
    #: Blocking oracle findings the bounded repair loop could not clear
    #: (``"<rule>: <payload>"``, deterministic order), 1.10.7. Empty for an
    #: oracle-clean layout. A non-strict :func:`~rule_engine.layout.layout`
    #: returns its best candidate with these surfaced instead of raising.
    layout_warnings: tuple[str, ...] = ()
    #: ``True`` when the scored or the legacy finish of this candidate ended with
    #: residual findings — the case in which a strict layout would have raised
    #: (1.10.7). A golden builder lays out with ``strict=True`` so it never ships
    #: a degraded diagram.
    degraded: bool = False
    #: 1.10.12 (WS4): what the automatic flow-aware ordering changed and why,
    #: one line per change plus a verdict line (``rule-engine-advise`` prints
    #: it). Empty when ``order="manual"`` or on the legacy path.
    order_report: tuple[str, ...] = ()
