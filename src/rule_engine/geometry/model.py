"""Geometry: model (split from the former rule_engine/geometry.py)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from rule_engine.constants import NODE_DECORATION_PREFIXES as _OVERLAY_RING_PREFIX
from rule_engine.constants import ROOT_LAYER_ID as _ROOT_LAYER_ID
from rule_engine.constants import is_boundary_container_style as _is_boundary_style
from rule_engine.constants import is_text_cell_style as _is_text_style
from rule_engine.drawio_model import Page, absolute_origin
from rule_engine.text_metrics import font_px_of

# The model grid step (draw.io ``gridSize`` default). Spacings and node origins
# are expected to be whole multiples of it (diagram-standards Layout Geometry).
GRID = 10


# The label band drawn *below* a node's icon (``verticalLabelPosition=bottom``).
# A node's on-canvas footprint is not just its 78x78 icon box — the service name
# renders in a band beneath it, and that band collides with the next row / the
# container border exactly as the icon does. The icon-only box (78x78) is
# therefore label-blind: it lets a label crowd or overflow a boundary while the
# padding/overlap checks pass. ``LABEL_BAND`` extends every node box downward by
# one label line so overlap and container-padding measure what the reader sees.
# One line at the 12px floor plus leading ~= 30px (three grid steps); this is a
# conservative floor, not a per-string measurement.
LABEL_BAND = 30


#: Leading of every caption line past the first (1.10.12 WS2): a wrapped
#: two-line caption is ``LABEL_BAND + CAPTION_LINE_H`` tall, so the padding,
#: overlap, label-band and legend checks measure the real wrapped footprint.
CAPTION_LINE_H = 16.0


# How far past a container border a node may spill and still be attributed to
# THAT container (v1.5.3 spill detection in ``check_container_padding``). A node
# that shares a container's column/row but has slid at most one row-step (the
# canonical 160px row rhythm) past its border is read as "fell out of this
# container", not "belongs to a container a tier away". Kept at one row-step so a
# node genuinely inside a sibling/parent tier further off is never mis-attributed.
_SPILL_REACH = 160


def _style_num(cell: str, name: str) -> float | None:
    """Read a numeric style token like ``exitX=0.25`` from a cell."""
    m = re.search(rf"\b{name}=([-0-9.]+)", cell)
    return float(m.group(1)) if m else None


def _style_token(cell: str, name: str) -> str | None:
    """Read a string style token like ``endArrow=open`` from a cell."""
    m = re.search(rf"\b{name}=([A-Za-z0-9_]+)", cell)
    return m.group(1) if m else None


@dataclass
class Box:
    """An absolute-coordinate rectangle for a node or container."""

    id: str
    x: float
    y: float
    w: float
    h: float
    #: The cell's ``fontSize`` (default 12). Text estimates scale with it
    #: (:mod:`rule_engine.text_metrics`); 12 reproduces the legacy constants.
    font_px: float = 12.0

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    def center(self) -> tuple[float, float]:
        return (self.x + self.w / 2.0, self.y + self.h / 2.0)

    def footprint(self, label_band: float = LABEL_BAND) -> Box:
        """Return this box grown downward by ``label_band`` for the node label.

        A node's visual footprint is its icon box plus the caption band drawn
        beneath it. The overlap and container-padding checks use the footprint,
        not the bare icon box, so a label that crowds the next row or a boundary
        border is caught (a purely icon-based test is label-blind)."""
        return Box(self.id, self.x, self.y, self.w, self.h + label_band, self.font_px)


@dataclass
class EdgeGeom:
    """An edge with its source/target ids, contact points, and waypoints."""

    id: str
    source: str
    target: str
    orthogonal: bool
    exit: tuple[float | None, float | None]
    entry: tuple[float | None, float | None]
    points: Sequence[tuple[float, float]] = field(default_factory=list)
    # Arrowhead form (draw.io ``endArrow`` token, e.g. "open"/"block"/"classic")
    # and stroke width in pt. Used by check_arrow_style (REVIEW.md D5).
    end_arrow: str | None = None
    end_fill: int | None = None
    stroke_width: float | None = None
    # Start-arrowhead form (draw.io ``startArrow`` token). An unspecified
    # ``startArrow`` resolves to ``none`` (a single-head edge), so this is
    # ``None`` for the common case. Used by ``edge-bidirectional`` (1.10.0,
    # Requirement 1): an edge with a non-``none`` start AND a non-``none`` end
    # arrowhead is a double-headed (bidirectional) edge.
    start_arrow: str | None = None
    # The edge's rendered label (its ``value``). A numbered flow-marker edge
    # carries a bare integer here (``"4"``); an unlabelled edge carries ``""``.
    # Used by the marker de-collision pass and ``marker-collision`` (1.10.5).
    label: str = ""
    # The label's position ALONG the edge as a signed fraction in ``[-1, 1]``:
    # draw.io stores it as the ``x`` of an ``mxGeometry relative="1"`` on the
    # edge, where 0 is the route midpoint, -1 the source end and +1 the target
    # end. ``None`` means the author pinned nothing, so the label renders at the
    # geometric midpoint (fraction 0) — the common case. Carried so the marker
    # de-collision pass can read and rewrite it deterministically (1.10.5).
    label_pos: float | None = None
    #: The edge label's ``fontSize`` (default 12).
    font_px: float = 12.0
    #: 1.22.0: the ``edgemode=<mode>`` token (``pull`` / ``return`` / ``loop``)
    #: or ``""``. A moded edge is exempt from ``edge-direction`` and ``back-edges``.
    mode: str = ""
    #: 1.23.0: the ``trunk=<id>`` token (a fan-out / fan-in bus group) or ``""``.
    trunk: str = ""
    #: 1.23.0: the edge carries ``kiroPin=1`` (a hand pin the author asks to be
    #: judged as a pin, ``edge-crosses-label`` reason ``pin-crosses-caption``).
    pinned: bool = False

    def exit_point(self, box: Box) -> tuple[float, float] | None:
        """Absolute exit contact on ``box``, or ``None`` when either fraction is unpinned."""
        fx, fy = self.exit
        if fx is None or fy is None:
            return None
        return (box.x + fx * box.w, box.y + fy * box.h)

    def entry_point(self, box: Box) -> tuple[float, float] | None:
        """Absolute entry contact on ``box``, or ``None`` when either fraction is unpinned."""
        fx, fy = self.entry
        if fx is None or fy is None:
            return None
        return (box.x + fx * box.w, box.y + fy * box.h)


@dataclass
class DiagramGeometry:
    """The parsed geometry: top-level node boxes, container boxes, and edges."""

    nodes: dict[str, Box] = field(default_factory=dict)
    containers: dict[str, Box] = field(default_factory=dict)
    edges: list[EdgeGeom] = field(default_factory=list)
    #: Container id -> its caption text (the group's ``value``). Used to size the
    #: left-aligned caption band in ``check_edge_crosses_container_label`` per its
    #: real text length, so a corridor clearing a SHORT caption (e.g. "az-a1") is
    #: not flagged while one slicing a LONG caption ("vpc-passive …") is.
    container_labels: dict[str, str] = field(default_factory=dict)
    #: Container id -> its raw style. Lets ``check_edge_crosses_container_label``
    #: locate the caption TEXT where draw.io draws it (``align`` / ``spacingLeft``)
    #: and flag a vertical leg cutting through it. Absent for a programmatic
    #: geometry, in which case only the legacy horizontal-run check applies.
    container_styles: dict[str, str] = field(default_factory=dict)
    #: Text-cell id -> its box. Text cells are deliberately excluded from
    #: ``nodes`` (the linter must not count a Legend as a node), but their
    #: geometry is needed to check that the Flow/Legend furniture sits in the
    #: right margin (``legend-placement``, v1.6.0).
    text_boxes: dict[str, Box] = field(default_factory=dict)
    #: Text-cell id -> its first line (the box heading, e.g. ``Flow``/``Legend``).
    text_headings: dict[str, str] = field(default_factory=dict)
    #: 1.23.0: text cells carrying ``kiroObstacle=1`` (an opt-in callout) that
    #: edges must keep clear of, like a Flow / Legend box.
    text_obstacles: set[str] = field(default_factory=set)
    #: Callout id (a text cell carrying ``overlay=callout``) -> its full text, and, for a callout
    #: drawn from a spec, the id of the node or container it explains (``kiroAnchor=<id>``)
    #: (1.24.0 PR B3). Both read by the callout rules; empty for a diagram without callouts.
    callout_texts: dict[str, str] = field(default_factory=dict)
    callout_anchors: dict[str, str] = field(default_factory=dict)
    #: Annotation-block id -> its box (1.13.0, feedback G). An annotation block is
    #: a ``text;``-styled labelled rectangle carrying the ``kiroAnnotation=1``
    #: style token — a NON-service labelled block (e.g. "Bedrock Guardrails",
    #: "MCP Connect Service") that has no official glyph and so is drawn as a
    #: titled box, NOT a service node. Because it is a text cell it is already
    #: skipped by ``node-count`` and ``verify-icon --strict`` (both key off
    #: :func:`is_text_cell_style`); the marker additionally records its box here
    #: so it is a PLACEABLE edge endpoint (``check_structural_integrity`` treats
    #: it as placeable), letting an edge legally terminate on it. Kept OUT of
    #: ``nodes`` so routing-pierce / geometric-containment / node-connectivity
    #: never treat it as a service node. Plain Flow/Legend furniture (no marker)
    #: stays in ``text_boxes`` only and remains an illegal endpoint.
    annotations: dict[str, Box] = field(default_factory=dict)
    #: Decorative group-box id (``flowgroup-*`` / ``bandgroup-*``) -> its box,
    #: caption and style (1.13.0). A group is NOT a node and NOT a Boundary
    #: container (it never counts toward node-count, geometric-containment or
    #: container-padding), but its caption strip and frame are obstacles: an edge
    #: running along the caption (``edge-crosses-container-label`` reason
    #: ``group:<id>``) or a marker on the frame (``marker-on-group-border``) is
    #: reported, and the finishing passes that reject a move adding a finding
    #: therefore keep routes off group captions.
    group_boxes: dict[str, Box] = field(default_factory=dict)
    group_labels: dict[str, str] = field(default_factory=dict)
    group_styles: dict[str, str] = field(default_factory=dict)
    #: Node id -> the overlay marker term it carries (``overlay=<term>`` in the
    #: cell, the vocabulary convention the CLI already reads). An overlay-marked
    #: node is exempt from ``node-connectivity``: a passive/standby peer may be
    #: drawn without edges precisely because the marker says so.
    overlay_nodes: dict[str, str] = field(default_factory=dict)
    #: Node id -> its decoded caption text (the cell ``value``). Lets the linter
    #: size a node's caption band from its real text width
    #: (:func:`node_caption_box`, 1.10.7). Empty for a programmatic geometry, in
    #: which case the icon-width band applies.
    node_labels: dict[str, str] = field(default_factory=dict)
    #: Node id -> its draw.io ``parent`` cell id (Wave C). A node parented to a
    #: boundary id is a structural MEMBER of that boundary; one parented to the
    #: root layer is a flat node. ``check_geometric_containment`` (Theme 27) uses
    #: this to tell a member from an interloper — a flat node drawn inside a
    #: boundary it is not parented to.
    node_parent_ids: dict[str, str] = field(default_factory=dict)
    #: Node id -> its raw draw.io ``style`` string (1.11.0 ITEM A). Lets the
    #: ``scope-placement`` rule read the ``scope=<network|regional|global>`` and
    #: ``external=1`` style tokens the shared builder emits, and recover a node's
    #: role from its ``image=``/``resIcon=`` icon reference — all from the parsed
    #: model, with no :class:`NodeSpec` in hand. Empty for a programmatic
    #: geometry, in which case a scope token / icon ref simply resolves to None.
    node_styles: dict[str, str] = field(default_factory=dict)
    #: Decoration id (``rolebadge-`` / ``attach-`` / ``nodemarker-`` /
    #: ``boxmarker-``) -> its absolute box (1.23.0 PR A4). Decorations are never
    #: nodes; the box lets the slide readability rules ask whether an edge
    #: label or arrowhead runs under one. Overlay rings are not recorded.
    decorations: dict[str, Box] = field(default_factory=dict)
    #: The model grid step this geometry was built with (``page.grid_size`` in
    #: ``build_geometry``, else the module :data:`GRID` default). Carried so the
    #: grid-alignment check judges node origins against the *page's* declared
    #: grid rather than a hard-coded 10 (honest-gates R1.7).
    grid: int = GRID


def build_geometry(page: Page) -> DiagramGeometry:
    """Build a :class:`DiagramGeometry` from a parsed
    :class:`~rule_engine.drawio_model.Page`.

    Only top-level nodes (parented to the root layer or a boundary container)
    and the boundary containers themselves are placed; embedded glyph sub-cells
    are ignored, exactly as the node-count parser does.

    Cells come from ``page.cells`` (the single ``.drawio`` parser owns the XML);
    absolute origins are resolved with
    :func:`~rule_engine.drawio_model.absolute_origin`, which raises
    ``DrawioParseError("parent-cycle:<id>")`` on a parent cycle rather than
    silently returning ``(0, 0)`` as the pre-1.7 local ``origin`` walker did. The
    grid step comes from ``page.grid_size`` (``mxGraphModel@gridSize``, else 10),
    not the module ``GRID`` default.
    """
    cells = page.cells

    geo = DiagramGeometry(grid=page.grid_size)

    # Boundary containers first (needed to classify node parents).
    boundary_ids = {
        cid
        for cid, cell in cells.items()
        if cell.vertex and _is_boundary_style(cid, cell.style.lower())
    }
    node_parents = {_ROOT_LAYER_ID} | boundary_ids

    # Document order (``cells`` is insertion-ordered), never set order: the
    # container dict order feeds finding offender lists, which must not vary
    # with PYTHONHASHSEED.
    for cid in cells:
        if cid not in boundary_ids:
            continue
        cell = cells[cid]
        g = cell.geom
        if g and g.w:
            ax, ay = absolute_origin(page, cid)
            geo.containers[cid] = Box(cid, ax, ay, float(g.w), float(g.h), font_px_of(cell.style))
            geo.container_labels[cid] = cell.label
            geo.container_styles[cid] = cell.style

    for cid, cell in cells.items():
        if not cell.vertex or cid in boundary_ids or not cell.visible:
            # A hidden (``visible="0"``) cell, e.g. a metadata-only slide title,
            # is not drawn and takes no canvas space (1.20.0).
            continue
        if (cid or "").startswith(_OVERLAY_RING_PREFIX):
            if cell.geom and cell.geom.w and not (cid or "").startswith("overlayring-"):
                dx, dy = absolute_origin(page, cid)
                geo.decorations[cid] = Box(
                    cid, dx, dy, float(cell.geom.w), float(cell.geom.h), font_px_of(cell.style)
                )
            # 1.13.0: the overlay ring drawn around a standby / supporting /
            # unconfirmed node is that node's shape channel, not a node.
            continue
        g = cell.geom
        if (cid or "").startswith(("flowgroup-", "bandgroup-")):
            # A 1.11.0 WS2 flow-group box (``flow_group_cells``) or a 1.13.0
            # band-group box (``band_group_cells``) is a purely DECORATIVE
            # context box drawn BEHIND its member nodes with no node shift. It is
            # neither a node (it must not be counted by
            # node-count, nor read as pierced by its members' own edges ->
            # ``straight-through``/``knee-through`` ERRORs) nor a Boundary
            # container (its members are parented to the root layer, not to it,
            # so promoting it would raise spurious ``geometric-containment`` /
            # ``container-padding`` findings on an intentional overlap). It has
            # ``fillColor=none`` and carries a non-Flow/Legend caption, so it is
            # not Flow/Legend furniture either. Skip it from every geometry set.
            # Mirrors the CLI-side skip in ``cli._parse_drawio_page`` so the two
            # parsers cannot drift. 1.13.0: its box, caption and style are kept
            # in ``group_*`` so its caption strip and frame act as obstacles.
            if g and g.w:
                ax, ay = absolute_origin(page, cid)
                geo.group_boxes[cid] = Box(cid, ax, ay, float(g.w), float(g.h))
                geo.group_labels[cid] = cell.label or ""
                geo.group_styles[cid] = cell.style or ""
            continue
        if _is_text_style(cell.style.lower()):
            # A text cell is NOT a node (it must never be counted by node-count),
            # but its box is recorded separately so the Flow/Legend furniture can
            # be checked against the diagram body (legend-placement).
            if g and g.w:
                ax, ay = absolute_origin(page, cid)
                geo.text_boxes[cid] = Box(cid, ax, ay, float(g.w), float(g.h))
                geo.text_headings[cid] = cell.lines[0] if cell.lines else ""
                if cell.style_map.get("kiroObstacle") == "1":
                    geo.text_obstacles.add(cid)
                if cell.style_map.get("overlay") == "callout":
                    geo.callout_texts[cid] = cell.label or ""
                    if cell.style_map.get("kiroAnchor"):
                        geo.callout_anchors[cid] = cell.style_map["kiroAnchor"]
                # 1.13.0 (feedback G): a text cell carrying the annotation marker
                # is a labelled NON-service block that may terminate an edge. It
                # stays a text cell (so node-count / verify-icon skip it) but is
                # ALSO recorded as a placeable endpoint so an edge to it does not
                # trip structural-integrity ``edge-unresolved``.
                if cell.style_map.get("kiroAnnotation") == "1":
                    geo.annotations[cid] = Box(cid, ax, ay, float(g.w), float(g.h))
            continue
        if cell.parent not in node_parents:
            continue
        if not g or not g.w:
            continue
        ax, ay = absolute_origin(page, cid)
        geo.nodes[cid] = Box(cid, ax, ay, float(g.w), float(g.h), font_px_of(cell.style))
        geo.node_labels[cid] = cell.label or ""
        geo.node_parent_ids[cid] = cell.parent
        geo.node_styles[cid] = cell.style or ""
        overlay = cell.style_map.get("overlay")
        if overlay:
            geo.overlay_nodes[cid] = overlay

    for cid, cell in cells.items():
        if not cell.edge:
            continue
        st = cell.style
        # Waypoints are authored relative to the edge's parent cell, so an edge
        # parented to a container carries container-relative points. Translate
        # every point by the parent's absolute origin so routing checks see
        # page coordinates (honest-gates R1.6). An edge on the root layer has a
        # parent origin of (0, 0), so its points are unchanged.
        pox, poy = absolute_origin(page, cell.parent)
        points = [(px + pox, py + poy) for px, py in cell.geom.points] if cell.geom else []
        # The label's along-edge position is the ``x`` of a ``relative="1"`` edge
        # geometry (0 == route midpoint, -1 source end, +1 target end). Absent /
        # non-relative geometry pins nothing, so the label renders at the
        # midpoint — recorded as ``None`` so the de-collision pass can tell an
        # unpinned label (free to move) from one the author fixed.
        label_pos = (
            cell.geom.x if cell.geom is not None and cell.geom.relative and cell.geom.x else None
        )
        end_fill_num = _style_num(st, "endFill")
        geo.edges.append(
            EdgeGeom(
                id=cid,
                source=cell.source or "",
                target=cell.target or "",
                orthogonal="orthogonaledgestyle" in st.lower(),
                exit=(_style_num(st, "exitX"), _style_num(st, "exitY")),
                entry=(_style_num(st, "entryX"), _style_num(st, "entryY")),
                points=points,
                end_arrow=_style_token(st, "endArrow"),
                end_fill=None if end_fill_num is None else int(end_fill_num),
                stroke_width=_style_num(st, "strokeWidth"),
                start_arrow=_style_token(st, "startArrow"),
                label=cell.label or "",
                label_pos=label_pos,
                font_px=font_px_of(st),
                mode=_style_token(st, "edgemode") or "",
                trunk=_style_token(st, "trunk") or "",
                pinned=_style_token(st, "kiroPin") == "1",
            )
        )

    return geo


# --------------------------------------------------------------------------- #
# Rule-adherence checks (1.10.6). Three declared rules the linter did not read,
# and the scored view of every routing rule the layout engine now minimises.
# --------------------------------------------------------------------------- #


def _box_inside(inner: Box, outer: Box) -> bool:
    """True when ``inner`` lies wholly within ``outer`` (borders inclusive)."""
    return (
        outer.x <= inner.x
        and inner.right <= outer.right
        and outer.y <= inner.y
        and inner.bottom <= outer.bottom
    )
