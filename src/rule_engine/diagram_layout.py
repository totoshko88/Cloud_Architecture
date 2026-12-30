"""Shared, provider-neutral diagram layout builder.

This module is the single source of truth for the **numeric layout geometry** of
every generated architecture diagram, so AWS, Azure, GCP, OCI, and generic
diagrams all share one look: the same icon size, the same label placement, the
same lane grid, the same container padding, and the same orthogonal edge routing
with distinct waypoint corridors.

The canonical values are taken from the AWS golden example
(``examples/aws/01-aws-agent-platform.drawio``), which is the reference diagram
for the standard (see ``.kiro/steering/diagram-standards.md`` → "Layout
Geometry"). Keeping them here — rather than duplicated in each per-provider
generator — means a future provider is added by supplying an *icon renderer*
(how to draw one node's glyph), not by re-deriving the layout.

Two icon-renderer strategies are provided:

- :func:`builtin_icon` — a node whose glyph is a built-in draw.io stencil id
  (e.g. ``mxgraph.aws4.resourceIcon``). One flat cell.
- :func:`image_icon` — a node whose glyph is a file-path image shape
  (``image;...;image=<path under the asset root>.svg``), used by the file-path
  providers (GCP official 2025 icons, Azure azure2). One flat cell.
- :func:`OciStencilIcon` — a node whose glyph is an embedded OCI stencil group
  (OCI ships no built-in draw.io library), with the stencil's baked-in caption
  stripped and the icon scaled square, so it matches the built-in-icon nodes.

Both strategies emit a node that the Linter counts as exactly one top-level node
(nested glyph sub-cells are the node's geometry, per
``rule_engine.cli._parse_drawio``).
"""

from __future__ import annotations

import base64
import logging
import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from typing import Any, cast

from rule_engine.engine_assets import locate_asset, sniff_mime
from rule_engine.plan_context import fresh_scoped
from rule_engine.text_metrics import char_w, font_px_of, furniture_char_w, scaled

# ---------------------------------------------------------------------------
# Canonical layout geometry (AWS reference). Do not fork these per provider.
# ---------------------------------------------------------------------------


def _xml_escape(text: str) -> str:
    """Escape text for safe interpolation into an XML attribute value.

    Theme 4 (REVIEW.md): every ``value="…"`` the builder emits is free-form
    display text (a node/boundary label, the title, an edge marker, a Flow/Legend
    line). An unescaped ``&``, ``<`` or ``>`` produces malformed XML that draw.io
    refuses to open — a latent crash the moment a label contains, say,
    ``Users & admins`` or ``t < 5ms``. The same five replacements as
    ``contract._xml_escape`` (``&`` first, so it never double-escapes the entities
    the others introduce). Callers that build a multi-line value join the escaped
    lines with the literal ``&#10;`` entity, which stays intact because its own
    ``&`` is never re-escaped (each line is escaped BEFORE the join).
    """
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


_ENTITY_RE = re.compile(r"&(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);")


def _style_attr(style: str) -> str:
    """Escape a ``style`` string for an XML attribute, exactly once.

    A style is not free text, but it can carry one: an icon path such as
    ``Category Icons/Web & Mobile/...svg`` is interpolated into
    ``style="..."``, and a bare ``&`` makes the document malformed. A string
    with no special character is returned unchanged (golden outputs stay
    byte-identical), and an existing XML entity (``&amp;``, ``&#10;``) is kept
    so the writer can be applied at several stages without double-escaping.
    ``;`` cannot be escaped (it separates tokens), so icon paths are checked
    by :func:`image_icon` instead.
    """
    out: list[str] = []
    i = 0
    for m in _ENTITY_RE.finditer(style):
        out.append(_raw_escape(style[i : m.start()]))
        out.append(m.group(0))
        i = m.end()
    out.append(_raw_escape(style[i:]))
    return "".join(out)


def _raw_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


#: Square icon footprint in model units. The node's cell is exactly this size so
#: the bottom label hugs the icon (AWS reference uses 78x78).
ICON_SIZE = 78

#: Grid step (matches draw.io ``gridSize``). Spacings are whole multiples of it.
GRID = 10

#: Horizontal distance between adjacent node columns (lanes read left→right).
COL_STEP = 220

#: Vertical distance between adjacent node rows.
ROW_STEP = 160

#: Minimum padding between a container border and its children / a nested
#: container (>= one grid step, per diagram-standards Container Padding).
CONTAINER_PAD = 30

#: Standard stair step distance (3 grid steps = 30px). The first waypoint off
#: an exit point steps out by this amount before the vertical turn, keeping
#: all stair corners consistent and visually balanced (neither too cramped
#: at 10px nor too loose at 60-70px). Per diagram-standards Edge Routing.
STAIR_STEP = 3 * GRID

#: Minimum on-diagram font size, in px. AWS diagram conventions require a
#: >= 12px floor for readability/accessibility (see diagram-standards.md
#: "Accessibility & Contrast" and the ``min-font-size`` lint rule). Every text
#: style below (labels, boundaries, legends) sits at or above this value.
MIN_FONT_SIZE = 12

#: Minimum edge stroke width in pt (AWS convention: lines >= 1pt). The shared
#: builder draws edges at this width; the ``arrow-style`` lint rule flags thinner.
EDGE_STROKE_WIDTH = 1.5

#: The Variant A finishing passes ``build_diagram`` plans, in order (FEAT-004,
#: 1.13.0). G33 (1.11.0) skipped all three at >= 20 nodes; that gate is gone:
#: the planners carry a work budget (``caption_routing._ADMISSIBLE_BUDGET``) and
#: the result is kept only when it is no worse (:func:`_no_worse`). When the
#: full plan fails that guard, ``_FINISH_PASSES[1:]`` (crossing, collinear, band caption,
#: the caption plan dropped) is tried under the same guard.
_FINISH_PASSES = ("caption", "crossing", "collinear", "bandcaption")

#: Standard node label style suffix (label sits directly under the icon). The
#: label font is held at ``MIN_FONT_SIZE`` so node captions clear the 12px floor.
#: Every service/resource node caption renders on an opaque white background so
#: an edge that passes over the label band never strikes through the text
#: (diagram-standards → Accessibility & Contrast; the caption must stay legible
#: even where a line crosses it). This is the default; a node inside a filled
#: container may override it with the local fill via ``node.label_bg`` (draw.io
#: takes the LAST occurrence of a style key, and ``overlay_suffix`` appends the
#: override after this default).
_LABEL_BG = "#FFFFFF"
_LABEL_STYLE = (
    "verticalLabelPosition=bottom;verticalAlign=top;align=center;"
    f"fontSize={MIN_FONT_SIZE};fontStyle=0;labelBackgroundColor={_LABEL_BG}"
)

#: Boundary stroke colors (diagram-standards Legend): dashed green stack
#: boundary, dashed blue network boundary. Providers with an official group
#: shape (AWS) may override via ``boundary_style``.
STACK_BOUNDARY_STROKE = "#00A000"
NETWORK_BOUNDARY_STROKE = "#0062AD"

# Every text/legend/note box carries uniform inner padding of one grid step on
# all four sides (spacing*=GRID) so no line of text abuts the border — the
# reference audit as-built uses spacing*=10 and the shared builder must match
# (see .kiro/steering/diagram-standards.md → Container Padding / text boxes).
_TEXT_STYLE = (
    f"text;html=1;align=left;verticalAlign=top;fontSize={MIN_FONT_SIZE};"
    "whiteSpace=wrap;strokeColor=#000000;fillColor=#FFFFFF;"
    f"spacingLeft={GRID};spacingRight={GRID};spacingTop={GRID};spacingBottom={GRID}"
)

# ---------------------------------------------------------------------------
# Presentation skin (1.11.0 WS1) — style channels ONLY, never geometry.
# ---------------------------------------------------------------------------
# A Skin restyles furniture borders, edge colour, and (later) numeric markers
# without moving a single node or edge coordinate. Every field defaults to the
# value that reproduces the 1.10.12 byte output, so a diagram with no Skin — or
# the default Skin — renders byte-identically (proven by regen_examples.py
# --check). The furniture/edge channels are pure style: no geometry consumer
# (legend-placement, marker-*, container-*) reads a furniture or edge COLOUR, so
# changing them cannot shift a verdict. The marker badge is a separate,
# geometry-bearing feature (WS1 task 2) and is not carried here yet.

#: Furniture border presets for the Flow/Legend text boxes.
_FURNITURE_STROKE = {
    "black": "#000000",  # 1.10.12 default — byte-identical
    "light": "#B3B3B3",  # neutral light grey
    "none": "none",  # borderless
    # "brand" is resolved per diagram from the provider boundary stroke by the
    # caller (draw_cli), which knows the provider; the renderer receives the
    # already-resolved hex via edge_stroke/furniture overrides.
}


_HEX_COLOR_RE = re.compile(r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})")

#: Named Skin presets. ``soft`` (the DEFAULT since Unreleased): Flow and Legend
#: boxes with no border, a light grey fill and dark grey text (#232F3E on
#: #F2F3F3 is about 11.5:1, above the 4.5:1 text-contrast floor). ``classic``
#: reproduces the pre-change look (black border, white fill, default text colour)
#: byte for byte. Sizing is untouched: only style tokens change.
SKIN_PRESETS: dict[str, dict[str, str | None]] = {
    "soft": {
        "furniture_stroke": "none",
        "furniture_fill": "#F2F3F3",
        "furniture_font_color": "#232F3E",
    },
    "classic": {
        "furniture_stroke": "black",
        "furniture_fill": "#FFFFFF",
        "furniture_font_color": None,
    },
}


@dataclass(frozen=True)
class Skin:
    """Presentation-only style choices.

    The defaults are the ``soft`` look. ``Skin.preset("classic")`` reproduces the
    1.10.12 look (black border, white fill) byte for byte.

    - ``furniture_stroke``: border of the Flow/Legend boxes
      (``none`` default | ``black`` | ``light`` | an explicit ``#RRGGBB``).
    - ``furniture_fill`` / ``furniture_font_color``: fill and text colour of the
      Flow/Legend boxes (default ``#F2F3F3`` / ``#232F3E``; ``None`` font colour
      emits no ``fontColor`` token).
    - ``edge_stroke``: edge line colour. ``None`` (default) emits NO
      ``strokeColor`` token, byte-identical to today (draw.io default black);
      a hex adds ``strokeColor=<hex>`` to every edge.
    - ``marker_badge``: numeric-marker form (``none`` default = inline bold
      text, the only byte-inert value). ``circle``/``square`` are the
      geometry-bearing badge forms delivered by WS1 task 2; carried here so the
      field exists, but the renderer treats any non-``none`` value as a no-op
      until the badge renderer lands.
    """

    furniture_stroke: str = "none"
    edge_stroke: str | None = None
    marker_badge: str = "none"
    #: Font size (px) of the Flow / Legend text boxes. The default 12 emits the
    #: legacy style and the legacy 5.6px/char, 16px/line box sizing; any other
    #: value scales the style token and both estimates with it.
    font_px: float = 12.0
    #: Slide-class font model (1.22.0, opt-in; FB-26/58/87, see
    #: :func:`rule_engine.slide.slide_skin`). ``None`` keeps the 12px / 16px
    #: legacy styles byte for byte.
    #: Title cell font (px); the cell height follows it.
    title_px: float | None = None
    #: Font (px) of a numbered edge marker, and of any other edge text label.
    marker_px: float | None = None
    edge_text_px: float | None = None
    #: Size Flow / Legend boxes with the conservative caption advance
    #: (:func:`~rule_engine.text_metrics.char_w`) instead of the tight 5.6px
    #: furniture estimate, so a wrapped line never overflows its box (FB-99).
    measured_text: bool = False
    #: Node caption font (px), 1.23.0 slide font model. ``None`` keeps each
    #: renderer's own ``fontSize`` (12) byte for byte. The geometry reads the
    #: caption size from the style, so caption checks see the larger text; the
    #: layout's caption band is NOT resized (author the spacing for it).
    label_px: float | None = None
    #: Fill of the Flow / Legend boxes (``#RGB`` / ``#RRGGBB``). The default
    #: ``#FFFFFF`` is the legacy fill, byte for byte. A bad value is a SpecError.
    furniture_fill: str = "#F2F3F3"
    #: Text colour of the Flow / Legend boxes. ``None`` emits no ``fontColor``
    #: token (draw.io black); a hex adds one.
    furniture_font_color: str | None = "#232F3E"

    def __post_init__(self) -> None:
        if self.furniture_fill == "#F2F3F3" and self.furniture_font_color == "#232F3E":
            return  # defaults: valid, and DEFAULT_SKIN is built at import time
        from rule_engine.layout.base import SpecError

        for name, val in (
            ("furniture_fill", self.furniture_fill),
            ("furniture_font_color", self.furniture_font_color),
        ):
            if val is None and name == "furniture_font_color":
                continue
            if not isinstance(val, str) or not _HEX_COLOR_RE.fullmatch(val):
                raise SpecError(f"Skin.{name} must be a #RGB or #RRGGBB colour, got {val!r}")

    @classmethod
    def preset(cls, name: str) -> Skin:
        """A named Skin preset (see :data:`SKIN_PRESETS`); unknown name is a SpecError."""
        if name not in SKIN_PRESETS:
            from rule_engine.layout.base import SpecError

            raise SpecError(
                f"unknown Skin preset {name!r}; known: {', '.join(sorted(SKIN_PRESETS))}"
            )
        p = SKIN_PRESETS[name]
        return cls(
            furniture_stroke=str(p["furniture_stroke"]),
            furniture_fill=str(p["furniture_fill"]),
            furniture_font_color=p["furniture_font_color"],
        )

    def furniture_stroke_hex(self) -> str:
        """The resolved stroke colour token for a furniture box style."""
        return _FURNITURE_STROKE.get(self.furniture_stroke, self.furniture_stroke)


#: The default Skin (the ``soft`` look; ``Skin.preset("classic")`` is the old one).
DEFAULT_SKIN = Skin()


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class Node:
    """One diagram node placed at (x, y) with an ``ICON_SIZE`` square footprint."""

    id: str
    label: str
    x: int
    y: int
    # Icon renderer: given (node, parent_id) returns the full <mxCell> XML for
    # this node (a single top-level cell, plus any nested glyph geometry).
    render: IconRenderer = field(repr=False, default=None)  # type: ignore[assignment]
    #: Optional overlay marker term (Overlay Vocabulary), e.g. ``"standby"``.
    #: Rendered by :func:`overlay_suffix` as a dashed outline plus the
    #: machine-readable ``overlay=<term>`` token the linter reads.
    overlay: str | None = None
    #: Optional human display label for ``overlay`` (1.19.0, opt-in; FB-03).
    #: Written as ``overlaylabel=<text>`` next to ``overlay=<term>``; the
    #: machine token stays the key everywhere. Set via ``build_diagram(
    #: overlay_labels=...)`` or directly; see :func:`check_overlay_label`.
    overlay_label: str | None = None
    #: Optional emphasis (1.20.0, opt-in; FB-23, FB-09): ``"muted"`` draws the
    #: node at reduced opacity (:data:`EMPHASIS_MUTED_OPACITY`, the glyph is never
    #: recoloured), ``"highlight"`` outlines it with a heavy ring. Written as
    #: ``emphasis=<term>`` (see :func:`emphasis_suffix`); the Legend must name it
    #: (``emphasis-legend-coverage``). ``standby`` + ``muted`` is the neutral
    #: "dimmed, not running until recovery" state.
    emphasis: str | None = None
    #: Optional display label for ``emphasis`` (``emphasislabel=<text>``), the
    #: same mechanism as ``overlay_label``.
    emphasis_label: str | None = None
    #: Caption background colour; set by ``build_diagram`` only for a node whose
    #: caption an edge painted beneath it crosses (see ``_edge_slots``).
    label_bg: str | None = None
    #: Optional **effective-scope override** (1.11.0 ITEM A). When a node carries
    #: an explicit ``NodeSpec.scope`` (a VPC-attached ``serverless_fn``, a
    #: ``scope=regional`` WAF-on-ALB — Theme 14), it is emitted as a
    #: ``scope=<network|regional|global>`` style token so the ``scope-placement``
    #: lint reads the node's effective scope straight from the parsed model
    #: (round-tripping ``effective_scope``'s override). ``None`` emits NOTHING, so
    #: a node with no override carries no token and the lint falls back to the
    #: node's role → ``ROLE_SCOPE`` — which keeps every pre-ITEM-A golden
    #: byte-identical.
    scope: str | None = None
    #: 1.11.0 ITEM B (SEP audit E-02/E-03, correction R2-2). ``True`` when the
    #: source ``NodeSpec.external`` is set. Emitted as an ``external=1`` style
    #: token (see :func:`overlay_suffix`) so the ``scope-placement`` lint
    #: (FEAT-001) can read, straight from the parsed model, that the node is an
    #: external one placed outside the cloud boundaries — its external-in-account
    #: case exempts an ``external=1`` node that sits OUTSIDE the account. ``False``
    #: emits NOTHING, so a pre-ITEM-B golden carries no token.
    external: bool = False
    #: 1.25.0 (FB-HM6-1, opt-in): the name of a declared supporting cluster the
    #: node belongs to, emitted as a ``cluster=<name>`` style token. A connected
    #: component whose every node carries one is not reported by
    #: ``graph-islands``. ``None`` emits NOTHING (byte-inert).
    cluster: str | None = None
    #: 1.14.0 (RE-FB-002): the node's diagram role (``mappings/roles.yaml``).
    #: ``build_diagram`` keeps it only when another role of the same glyph
    #: family (``glyph_family`` in ``mappings/<provider>-icons.yaml``) shares
    #: the canvas; it is then emitted as a ``role=<name>`` style token, and the
    #: mapping's ``badge`` is drawn on the icon (:func:`role_badge_cell`), so
    #: two look-alike glyphs never rely on their captions alone. ``None`` (and a
    #: role with no look-alike on the canvas) emits NOTHING (byte-inert).
    role: str | None = None
    #: 1.14.0: an explicit role badge (``GR``, ``KB``), overriding the mapping.
    #: A non-empty badge is always drawn, look-alike or not.
    badge: str | None = None
    #: 1.22.0 (FB-117): "attached to" tags, an association that is not a network
    #: hop (a WAF on an ALB, a policy at a gateway). Each short tag is drawn as
    #: a small cell stacked down the icon's left edge (:func:`attachment_cells`),
    #: so the relation needs no edge. Empty emits NOTHING (byte-inert); the
    #: author names each tag in the Legend.
    attachments: tuple[str, ...] = ()
    #: 1.22.0 (FB-41, FB-57, FB-63): opt-in step or tier markers, a short letter
    #: or number (``"1"``, ``"A"``, at most :data:`MARKER_MAX_CHARS` characters)
    #: drawn as a dark disc on the icon's top-left corner
    #: (:func:`marker_cells`), for a step that is a property of the node and has
    #: no edge to carry it. Empty emits NOTHING (byte-inert); the author names
    #: each marker in the Flow list or the Legend (lint ``node-marker``).
    markers: tuple[str, ...] = ()
    #: 1.23.0 (FB-49, FB-80, FB-110; opt-in): the side of the icon the caption
    #: is drawn on: ``"bottom"`` (default, emits NOTHING, byte-inert), ``"top"``,
    #: ``"right"`` or ``"left"``. :func:`_render_node` writes the matching label
    #: tokens (:func:`rule_engine.geometry.captions.label_side_style`) and every
    #: lint reads them back through ``caption_box``. ``"auto"`` (1.24.0,
    #: opt-in) lets :func:`build_diagram` pick the side from the edges' contact
    #: faces (:func:`resolve_auto_label_sides`); the drawn cell carries the
    #: chosen concrete side, never ``auto``.
    label_side: str = "bottom"


# Visual encoding of an overlay marker. diagram-standards → *Icon Fidelity*
# forbids customising a pack icon (no forced fill, no recoloured stroke), so an
# overlay must be ADDITIVE: the shape channel is a **dashed outline** on the
# node's own cell, never a repaint of the glyph. The other two channels are the
# node's label token (e.g. ``…-standby``) and the Legend entry, so the marker
# survives grayscale printing and colour-vision deficiency.
_OVERLAY_SHAPE = {
    "standby": "dashed=1;dashPattern=6 4",
    # 1.10.12 WS5 (C13): an ops / observability service (monitoring, CI state,
    # a config store) that supports the workload but is not a step of its
    # data flow. A dotted outline, distinct from the dashed ``standby`` ring.
    "supporting": "dashed=1;dashPattern=1 3",
    # 1.13.0 (feedback): an UNCONFIRMED / tentative inventory item (the
    # standards' ``[?]`` convention) — rendered dashed with a long-gap pattern
    # distinct from standby/supporting. First-class so ``overlay-legend-coverage``
    # is satisfied by the standard Legend line below instead of a WARNING.
    "unconfirmed": "dashed=1;dashPattern=8 8",
    # 1.13.0 phase 3 item 18: a node with NO KNOWN CALLER — a truthfully
    # disconnected cluster whose upstream caller is not in inventory (03's
    # strapi-alb / ECS / RDS). A dotted-dashed outline, distinct from the others.
    # ``graph-islands`` and ``node-connectivity`` exempt any overlay-marked node
    # (``geo.overlay_nodes``), so this term is the sanctioned declaration of why
    # a cluster has no inbound edge — the honest alternative to a fabricated one.
    "no-known-caller": "dashed=1;dashPattern=1 2",
    # 1.14.0 (RE-FB-001): the two FINDINGS terms of the canonical vocabulary
    # (diagram-standards → *Overlay Vocabulary*). Before 1.14.0 they had no
    # entry, so ``overlay_ring_cell`` drew NOTHING for them while the Legend
    # still claimed a red dashed box: a missing guardrail looked deployed.
    "spec-required-not-deployed": "dashed=1;dashPattern=6 3",
    "observability-overlay": "dashed=0",
    # 1.21.0 (FB-FDE-16): a node that MAY BE ABSENT in a given deployment.
    # A short-dash outline, distinct from every pattern above and from
    # ``unconfirmed`` (which means "not verified", not "optional").
    "optional": "dashed=1;dashPattern=3 5",
}

#: Ring stroke per overlay term (1.14.0). A term not listed uses the neutral
#: :data:`OVERLAY_RING_STROKE`. The finding terms carry the vocabulary colour
#: (red ``#D64550`` / blue ``#0062AD``), always double-encoded with the dash
#: pattern and the Legend line, so the meaning never rides on colour alone.
_OVERLAY_RING_COLOUR = {
    "spec-required-not-deployed": "#D64550",
    "observability-overlay": "#0062AD",
}
#: Ring stroke width per overlay term (1.14.0); default 1.5. A finding ring is
#: heavier so it reads at a glance and in grayscale.
_OVERLAY_RING_WIDTH = {
    "spec-required-not-deployed": 2.5,
    "observability-overlay": 2.5,
}

#: Every overlay term the engine renders (a ring cell + a standard Legend line).
OVERLAY_TERMS = frozenset(_OVERLAY_SHAPE)

#: 1.22.0: the opt-in edge modes (``Edge.mode``) and the Legend line each needs.
#: A moded edge is exempt from ``edge-direction`` and ``back-edges``.
EDGE_MODES = frozenset({"pull", "return", "loop"})
EDGE_MODE_LEGEND_LINES = {
    "pull": "pull = consumer reads from the source (arrow may run against the flow)",
    "return": "return = response / callback to the caller (arrow runs against the flow)",
    "loop": "loop = feedback or retry cycle back to an earlier step",
    "control": "control = dotted line: control, recovery or management path, not a data flow",
}

#: The standard Legend line for each overlay term a builder can emit
#: (:func:`overlay_legend_lines`). Each names the term as a whole token, which
#: is what ``overlay-legend-coverage`` checks.
OVERLAY_LEGEND_LINES = {
    "standby": "standby = passive peer (dashed outline); edges mirror the active side",
    "supporting": "supporting = ops / observability service (dotted outline); not a data-flow step",
    "unconfirmed": "unconfirmed = tentative / not yet confirmed (dashed outline, [?]); verify before relying on it",
    "no-known-caller": "no known caller = upstream caller not in inventory (dotted-dashed outline); the cluster's inbound edge is unknown, not missing",
    "spec-required-not-deployed": "spec-required-not-deployed = required by the spec, not deployed (red dashed outline)",
    "observability-overlay": "observability-overlay = observability finding (blue solid outline)",
    "optional": "optional = may be absent in a given deployment (short-dashed outline)",
}


#: Legend line for a drawn :class:`Callout` (1.21.0); ``build_diagram`` appends it
#: when ``callouts`` is non-empty and the Legend does not name the term yet.
CALLOUT_LEGEND_LINE = "callout = explanatory note (text box); not a node"


#: The overlay RING (1.13.0): ``dashed=1`` on an ``image;`` cell has no stroke
#: to dash, and an aws4 ``resourceIcon``'s ``strokeColor`` is the glyph colour
#: (recolouring forbidden), so the overlay's shape channel is a separate
#: borderless ring cell around the icon, inflated by this many px per side.
OVERLAY_RING_PAD = 4
#: Neutral ring colour (#545B64, 6.9:1 on white); never a pack colour.
OVERLAY_RING_STROKE = "#545B64"


def overlay_ring_cell(n: Node, parent: str = "1", origin: tuple[float, float] = (0, 0)) -> str:
    """The ``overlayring-<id>`` cell outlining ``n`` (``""`` when ``n`` carries
    no overlay term with a shape, see :data:`_OVERLAY_SHAPE`). ``parent`` /
    ``origin``: the node's own host cell and its absolute origin, so the ring
    nests with the node. Every parser skips the cell by its id prefix
    (``constants.OVERLAY_RING_PREFIX``); it is neither a node nor a boundary."""
    shape = _OVERLAY_SHAPE.get(n.overlay or "")
    if not shape and n.emphasis == "highlight":
        # 1.20.0 (FB-23): a highlighted node with no overlay gets a solid heavy ring.
        shape = "dashed=0"
    if not shape:
        return ""
    from rule_engine.constants import OVERLAY_RING_PREFIX

    pad = OVERLAY_RING_PAD
    x, y = n.x - origin[0] - pad, n.y - origin[1] - pad
    term = n.overlay or ""
    colour = _OVERLAY_RING_COLOUR.get(term, OVERLAY_RING_STROKE)
    width = _OVERLAY_RING_WIDTH.get(term, 1.5)
    if n.emphasis == "highlight":
        width = max(width, EMPHASIS_HIGHLIGHT_WIDTH)
    style = (
        "rounded=1;arcSize=6;absoluteArcSize=1;fillColor=none;"
        f"strokeColor={colour};strokeWidth={width:g};{shape};"
        "pointerEvents=0;editable=0;"
    )
    return (
        f'        <mxCell id="{OVERLAY_RING_PREFIX}{n.id}" value="" style="{_style_attr(style)}" '
        f'vertex="1" parent="{parent}">\n'
        f'          <mxGeometry x="{x:g}" y="{y:g}" width="{ICON_SIZE + 2 * pad}" '
        f'height="{ICON_SIZE + 2 * pad}" as="geometry" />\n'
        "        </mxCell>\n"
    )


#: Role badge geometry (1.14.0, RE-FB-002): a small tag inside the icon's
#: top-right corner. Height 18 holds one 12px line; width grows per character.
ROLE_BADGE_H = 18
_ROLE_BADGE_CHAR_W = 8
_ROLE_BADGE_INSET = 2


def role_badge_cell(n: Node, parent: str = "1", origin: tuple[float, float] = (0, 0)) -> str:
    """The ``rolebadge-<id>`` cell tagging ``n`` with its role badge (``""``
    when the node carries no badge). An opaque white tag with a dark border and
    bold 12px text (contrast 16:1) drawn ON TOP of the icon's top-right corner:
    additive, never a recolour of the pack glyph. Every parser skips it by its
    id prefix (``constants.ROLE_BADGE_PREFIX``): it is not a node, not a text
    box and not a boundary."""
    badge = (n.badge or "").strip()
    if not badge:
        return ""
    from rule_engine.constants import ROLE_BADGE_PREFIX

    w = max(22, _ROLE_BADGE_CHAR_W * len(badge) + 8)
    x = n.x - origin[0] + ICON_SIZE - w - _ROLE_BADGE_INSET
    y = n.y - origin[1] + _ROLE_BADGE_INSET
    style = (
        "rounded=1;arcSize=20;whiteSpace=nowrap;html=1;fillColor=#FFFFFF;"
        "strokeColor=#16191F;strokeWidth=1;fontColor=#16191F;fontSize=12;"
        "fontStyle=1;align=center;verticalAlign=middle;spacing=0;"
        "pointerEvents=0;editable=0;"
    )
    return (
        f'        <mxCell id="{ROLE_BADGE_PREFIX}{n.id}" value="{_xml_escape(badge)}" '
        f'style="{_style_attr(style)}" vertex="1" parent="{parent}">\n'
        f'          <mxGeometry x="{x:g}" y="{y:g}" width="{w}" height="{ROLE_BADGE_H}" '
        'as="geometry" />\n'
        "        </mxCell>\n"
    )


def attachment_cells(n: Node, parent: str = "1", origin: tuple[float, float] = (0, 0)) -> str:
    """The ``attach-<id>-<i>`` tag cells for ``n.attachments`` (``""`` when none).

    Same look as the role badge (opaque white, dark border, bold 12px, 16:1
    contrast) so the tags never recolour the glyph, stacked down the icon's left
    edge, one :data:`ROLE_BADGE_H` row each. Every parser skips them by the
    ``constants.ATTACHMENT_PREFIX`` id prefix: a tag is not a node, a text box or
    a boundary."""
    from rule_engine.constants import ATTACHMENT_PREFIX

    style = (
        "rounded=1;arcSize=20;whiteSpace=nowrap;html=1;fillColor=#FFFFFF;"
        "strokeColor=#16191F;strokeWidth=1;fontColor=#16191F;fontSize=12;"
        "fontStyle=1;align=center;verticalAlign=middle;spacing=0;"
        "pointerEvents=0;editable=0;"
    )
    out: list[str] = []
    for i, tag in enumerate(t.strip() for t in n.attachments):
        if not tag:
            continue
        w = max(22, _ROLE_BADGE_CHAR_W * len(tag) + 8)
        x = n.x - origin[0] + _ROLE_BADGE_INSET
        y = n.y - origin[1] + _ROLE_BADGE_INSET + i * (ROLE_BADGE_H + _ROLE_BADGE_INSET)
        if _marker_texts(n.markers):
            y += _MARKER_D // 2 + _ROLE_BADGE_INSET  # clear the corner marker disc
        out.append(
            f'        <mxCell id="{ATTACHMENT_PREFIX}{n.id}-{i}" value="{_xml_escape(tag)}" '
            f'style="{_style_attr(style)}" vertex="1" parent="{parent}">\n'
            f'          <mxGeometry x="{x:g}" y="{y:g}" width="{w}" height="{ROLE_BADGE_H}" '
            'as="geometry" />\n'
            "        </mxCell>\n"
        )
    return "".join(out)


#: Longest marker text the badge is sized for (``Node.markers``); longer text
#: is drawn but reported by the ``node-marker`` lint rule.
MARKER_MAX_CHARS = 4
_MARKER_D = 24
_MARKER_GAP = 2
_MARKER_STYLE = (
    "rounded=1;arcSize=50;whiteSpace=nowrap;html=1;fillColor=#16191F;"
    "strokeColor=#FFFFFF;strokeWidth=1;fontColor=#FFFFFF;fontSize=12;"
    "fontStyle=1;align=center;verticalAlign=middle;spacing=0;"
    "pointerEvents=0;editable=0;"
)


def _marker_texts(markers: Sequence[str]) -> list[str]:
    """Non-blank marker texts; a control character (illegal in XML) is dropped."""
    cleaned = ("".join(c for c in (m or "") if c.isprintable()).strip() for m in markers)
    return [m for m in cleaned if m]


def _marker_width(text: str) -> int:
    return max(_MARKER_D, _ROLE_BADGE_CHAR_W * len(text) + 8)


def marker_cells(
    owner_id: str,
    markers: Sequence[str],
    x: float,
    y: float,
    parent: str = "1",
    *,
    prefix: str = "nodemarker-",
    from_right: bool = False,
) -> str:
    """The ``<prefix><owner>-<i>`` marker disc cells (``""`` when none).

    ``(x, y)`` is the corner the discs hang on, in ``parent``'s frame. Discs
    centre on the corner and stack away from it (right for a node's top-left
    corner, left for a container's top-right corner when ``from_right``). Every
    parser skips them by id prefix (``constants.MARKER_PREFIXES``)."""
    out: list[str] = []
    offset = 0.0
    for i, text in enumerate(_marker_texts(markers)):
        w = _marker_width(text)
        cx = x - w / 2 - offset if from_right else x - _MARKER_D / 2 + offset
        offset += w + _MARKER_GAP
        out.append(
            f'        <mxCell id="{prefix}{owner_id}-{i}" value="{_xml_escape(text)}" '
            f'style="{_style_attr(_MARKER_STYLE)}" vertex="1" parent="{parent}">\n'
            f'          <mxGeometry x="{cx:g}" y="{y - _MARKER_D / 2:g}" width="{w}" '
            f'height="{_MARKER_D}" as="geometry" />\n'
            "        </mxCell>\n"
        )
    return "".join(out)


def node_marker_cells(n: Node, parent: str = "1", origin: tuple[float, float] = (0, 0)) -> str:
    """Marker discs for ``n.markers`` on the icon's top-left corner."""
    return marker_cells(n.id, n.markers, n.x - origin[0], n.y - origin[1], parent)


def boundary_marker_cells(b: Boundary) -> str:
    """Marker discs for ``b.markers`` on the box's top-right corner."""
    from rule_engine.constants import BOX_MARKER_PREFIX

    return marker_cells(
        b.id, b.markers, b.x + b.w, b.y, b.parent, prefix=BOX_MARKER_PREFIX, from_right=True
    )


def _title_provider(title: str) -> str | None:
    """The provider the title names as its first token, else ``None``."""
    from rule_engine.constants import PROVIDERS

    tok = (title or "").strip().split(" ", 1)[0].casefold()
    return tok if tok in PROVIDERS else None


def _resolve_role_badges(nodes: Sequence[Node], title: str) -> list[Node]:
    """Keep ``Node.role`` and fill ``Node.badge`` for every node whose glyph
    family has another role on this canvas (1.14.0, RE-FB-002); clear the role
    of every other node so it emits no token. An explicit ``Node.badge`` is
    kept. Byte-inert when no node carries a role."""
    if not any(n.role for n in nodes):
        return list(nodes)
    from rule_engine.icon_resolver import role_glyph

    provider = _title_provider(title)
    info = {}
    if provider:
        for n in nodes:
            if n.role and n.role not in info:
                info[n.role] = role_glyph(n.role, provider)
    roles_by_family: dict[str, set] = {}
    for n in nodes:
        g = info.get(n.role) if n.role else None
        if g and g["family"]:
            roles_by_family.setdefault(g["family"], set()).add(n.role)
    out: list[Node] = []
    for n in nodes:
        g = info.get(n.role) if n.role else None
        shared = bool(g and len(roles_by_family.get(g["family"], ())) > 1)
        if g is not None and shared:
            out.append(replace(n, badge=n.badge or g["badge"] or None))
        else:
            out.append(replace(n, role=None))
    return out


#: The label channel of the ``standby`` overlay (diagram-standards: dashed
#: outline + ``-standby`` label suffix + Legend entry).
_STANDBY_SUFFIX = "-standby"


def _already_standby_labelled(label: str) -> bool:
    """``True`` when ``label`` already names the standby channel, so the suffix
    must not be appended again (1.13.0 phase 3 item 16).

    Covers the hyphenated suffix the builder emits (``RDS-standby``) AND a label
    an author wrote with the word spelled out (``RDS standby`` → must stay
    ``RDS standby``, not become ``RDS standby-standby``). The last
    whitespace/hyphen-delimited token is compared case-insensitively.
    """
    tail = label.rstrip()
    if tail.lower().endswith(_STANDBY_SUFFIX):
        return True
    # Last word (split on whitespace OR hyphen) equals ``standby``.
    last = tail.replace("-", " ").split()
    return bool(last) and last[-1].lower() == "standby"


def _overlay_labelled(nodes: Sequence[Node]) -> list[Node]:
    """``nodes`` with ``-standby`` appended to every ``standby`` node whose
    label does not already name the standby channel (1.13.0). Idempotent, and
    does not double a label the author already wrote as ``… standby``."""
    out: list[Node] = []
    for n in nodes:
        if n.overlay == "standby" and not _already_standby_labelled(n.label):
            n = replace(n, label=n.label.rstrip() + _STANDBY_SUFFIX)
        out.append(n)
    return out


#: Shortest display label (chars) the coverage rules accept: a shorter one
#: would match Legend prose by accident.
OVERLAY_LABEL_MIN = 4
_OVERLAY_LABEL_BAD = frozenset(";=\"<>&'\n\r")


def check_overlay_label(term: str, label: str) -> str:
    """``label`` stripped, or ``ValueError``: an overlay display label is at
    least :data:`OVERLAY_LABEL_MIN` characters and holds none of ``; = " ' < >
    &`` or a newline (it is written into the style string and read back by
    splitting on ``=`` / ``:``)."""
    text = label.strip()
    if len(text) < OVERLAY_LABEL_MIN or any(c in _OVERLAY_LABEL_BAD for c in text):
        raise ValueError(
            f"overlay label for {term!r} must be >= {OVERLAY_LABEL_MIN} characters "
            f"and contain none of ; = \" ' < > & or a newline; got {label!r}"
        )
    return text


def _with_overlay_labels(
    nodes: Sequence[Node], overlay_labels: Mapping[str, str] | None
) -> list[Node]:
    """``nodes`` with ``overlay_labels[term]`` set on each node carrying that
    overlay term (a node's own ``overlay_label`` wins). Both sources are
    validated; a no-op (same nodes) when nothing is labelled."""
    labels = {t: check_overlay_label(t, v) for t, v in (overlay_labels or {}).items()}
    out: list[Node] = []
    for n in nodes:
        if n.overlay and n.overlay_label:
            n = replace(n, overlay_label=check_overlay_label(n.overlay, n.overlay_label))
        elif n.overlay and n.overlay in labels:
            n = replace(n, overlay_label=labels[n.overlay])
        out.append(n)
    return out


def _labelled_line(line: str, label: str) -> str:
    """``line`` (``<term> = <description>``) with the machine term replaced by
    ``label``."""
    return f"{label} = {line.split(' = ', 1)[1]}" if " = " in line else line


#: Emphasis terms (1.20.0, opt-in; FB-23). ``muted`` = reduced opacity;
#: ``highlight`` = heavy outline. Neither recolours a pack glyph.
EMPHASIS_TERMS = ("muted", "highlight")
#: Opacity (percent) of a muted node or container.
EMPHASIS_MUTED_OPACITY = 35
#: Ring / container stroke width of a highlighted cell.
EMPHASIS_HIGHLIGHT_WIDTH = 3

#: The standard Legend line per emphasis term (:func:`emphasis_legend_lines`).
EMPHASIS_LEGEND_LINES = {
    "muted": "muted = dimmed, not active in this scenario (reduced opacity)",
    "highlight": "highlight = emphasised (heavy outline)",
}


def check_emphasis(emphasis: str | None) -> str | None:
    """``emphasis`` unchanged, or ``ValueError`` unless ``None`` / a member of
    :data:`EMPHASIS_TERMS`."""
    if emphasis is not None and emphasis not in EMPHASIS_TERMS:
        raise ValueError(f"unknown emphasis {emphasis!r}; must be one of {EMPHASIS_TERMS}")
    return emphasis


def _with_emphasis_labels(items: Sequence[Any], emphasis_labels: Mapping[str, str] | None) -> list:
    """``items`` (nodes / boundaries) with ``emphasis_labels[term]`` set on each
    emphasised one without its own ``emphasis_label``; every emphasis and label
    is validated."""
    labels = {t: check_overlay_label(t, v) for t, v in (emphasis_labels or {}).items()}
    out: list = []
    for it in items:
        check_emphasis(it.emphasis)
        if it.emphasis and it.emphasis_label:
            it = replace(it, emphasis_label=check_overlay_label(it.emphasis, it.emphasis_label))
        elif it.emphasis and it.emphasis in labels:
            it = replace(it, emphasis_label=labels[it.emphasis])
        out.append(it)
    return out


def emphasis_legend_lines(
    nodes: Sequence[Node],
    boundaries: Sequence[Boundary] = (),
    emphasis_labels: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """The standard Legend lines for the emphasis terms ``nodes`` and
    ``boundaries`` carry, in first-use order (1.20.0, opt-in). A labelled term
    (here or by its own ``emphasis_label``) names the label instead of the
    token, which ``emphasis-legend-coverage`` accepts. No emphasis: ``()``."""
    out: list[str] = []
    for it in _with_emphasis_labels([*nodes, *boundaries], emphasis_labels):
        line = EMPHASIS_LEGEND_LINES.get(it.emphasis or "")
        if line and it.emphasis_label:
            line = _labelled_line(line, it.emphasis_label)
        if line and line not in out:
            out.append(line)
    return tuple(out)


def emphasis_suffix(item: Node | Boundary) -> str:
    """The style suffix that encodes ``item.emphasis``, or ``""``.

    ``muted``: ``emphasis=muted;opacity=35``. ``highlight``: ``emphasis=
    highlight`` (a node's heavy outline is its ring cell,
    :func:`overlay_ring_cell`; a container gets ``strokeWidth``). The glyph is
    never recoloured."""
    if not item.emphasis:
        return ""
    out = f";emphasis={item.emphasis}"
    if item.emphasis == "muted":
        out += f";opacity={EMPHASIS_MUTED_OPACITY}"
    elif isinstance(item, Boundary):
        out += f";strokeWidth={EMPHASIS_HIGHLIGHT_WIDTH}"
    if item.emphasis_label:
        out += f";emphasislabel={item.emphasis_label}"
    return out


def _with_edge_mode_lines(
    body: tuple[str, ...], edges: Sequence[Edge], derived: bool
) -> tuple[str, ...]:
    """1.22.0: add the standard Legend line of each edge mode / control style used,
    only when the Legend is derived (an explicit list is the caller's own)."""
    return (*body, *edge_mode_legend_lines(edges)) if derived else body


def edge_mode_legend_lines(edges: Sequence[Edge]) -> tuple[str, ...]:
    """The standard Legend lines for the edge modes and the control style the
    ``edges`` use (1.22.0), in first-use order; ``()`` when none is used."""
    out: list[str] = []
    for e in edges:
        for term in (e.mode, "control" if e.control else ""):
            line = EDGE_MODE_LEGEND_LINES.get(term)
            if line and line not in out:
                out.append(line)
    return tuple(out)


def overlay_legend_lines(
    nodes: Sequence[Node],
    edges: Sequence[Edge] = (),
    overlay_labels: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """The standard Legend lines for the overlay terms ``nodes`` (and ``edges``)
    carry, in first-use order (1.10.12 WS5; edges 1.13.0 phase 3 item 18). A term
    with no standard line is left to the builder's own Legend text.

    Nodes are scanned first, then edges, so a builder that marks an edge
    ``unconfirmed=True`` (an inventory-unbacked relationship) gets the standard
    ``unconfirmed`` Legend line automatically — which is what
    ``overlay-legend-coverage`` requires once the edge carries the
    ``overlay=unconfirmed`` style token. An edge with no overlay contributes
    nothing, so the default ``edges=()`` is byte-identical.

    ``overlay_labels`` (1.19.0, opt-in): ``{term: display label}``. A node
    whose term is labelled (here or by its own ``overlay_label``) gets the
    standard line with the label in place of the machine token, which
    ``overlay-legend-coverage`` accepts. ``None`` keeps the standard wording."""
    out: list[str] = []
    for n in _with_overlay_labels(nodes, overlay_labels):
        line = OVERLAY_LEGEND_LINES.get(n.overlay or "")
        if line and n.overlay_label:
            line = _labelled_line(line, n.overlay_label)
        if line and line not in out:
            out.append(line)
    for e in edges:
        term = "unconfirmed" if getattr(e, "unconfirmed", False) else ""
        line = OVERLAY_LEGEND_LINES.get(term)
        if line and line not in out:
            out.append(line)
    return tuple(out)


def overlay_suffix(node: Node) -> str:
    """Return the style suffix that encodes ``node.overlay``, or ``""``.

    Emits the dashed-outline shape channel plus ``overlay=<term>``, the token
    ``cli._parse_drawio`` / ``geometry.build_geometry`` read to know a node
    carries a marker (so ``overlay-legend-coverage`` can check it is documented
    and ``node-connectivity`` can exempt it).
    """
    out = ""
    if node.overlay:
        shape = _OVERLAY_SHAPE.get(node.overlay, "dashed=1")
        out = f";{shape};overlay={node.overlay}"
        if node.overlay_label:
            out += f";overlaylabel={node.overlay_label}"
    if node.role:
        # 1.14.0 (RE-FB-002): only set by ``build_diagram`` for a node whose
        # glyph family has another role on the canvas (``indistinguishable-
        # role-glyphs`` reads it); otherwise cleared, so no token is emitted.
        out += f";role={node.role}"
    if node.label_bg:
        # Set by ``build_diagram`` for a node whose caption an edge drawn beneath
        # it crosses: the caption is painted on the local background so the line
        # passes BEHIND the text instead of striking it through.
        out += f";labelBackgroundColor={node.label_bg}"
    if node.scope:
        # 1.11.0 ITEM A: round-trip an explicit effective-scope override so the
        # ``scope-placement`` lint reads it from the parsed model. Emitted ONLY
        # when set (a per-node override); an unset scope emits nothing, so a
        # pre-ITEM-A golden carries no token (the lint falls back to role scope).
        out += f";scope={node.scope}"
    if node.external:
        # 1.11.0 ITEM B: round-trip the external placement class so the
        # ``scope-placement`` lint (FEAT-001) reads ``external=1`` from the
        # parsed model. Emitted ONLY when set; an unset external emits nothing,
        # so a pre-ITEM-B golden carries no token.
        out += ";external=1"
    if node.cluster:
        out += f";cluster={node.cluster}"
    return out + emphasis_suffix(node)


@dataclass
class Edge:
    """One orthogonal edge with a numeric marker and explicit contact points."""

    id: str
    source: str
    target: str
    marker: str
    dashed: bool = False
    #: Theme 16 (1.10.10): a network-level PEERING relationship (VPC/VCN peering,
    #: a cross-cloud peering link), not a directional data-flow step. Rendered as
    #: a symmetric dashed line with NO arrowhead on either end (``startArrow=none;
    #: endArrow=none``) — a peering is bidirectional and undirected, so a single
    #: head would misstate it and a double head trips ``edge-bidirectional``.
    #: ``startArrow=none`` + ``endArrow=none`` passes both ``arrow-style`` (none
    #: is an accepted head) and ``edge-bidirectional`` (either end none → not
    #: double-headed). **1.11.0 G23:** a peering edge emits an EMPTY on-canvas
    #: value — the Theme-16 marker word (``peering``) is no longer painted on the
    #: line (out of standard); a peering is documented in the Flow narrative, or
    #: materialized into a ``vpc_peering`` resource node on a network topology
    #: view (:mod:`rule_engine.layout.peering`). The marker is still carried on
    #: the spec (never a numeric flow step), so it never enters the flow-marker
    #: hygiene passes.
    peering: bool = False
    #: 1.13.0 phase 3 item 18: an UNCONFIRMED / inventory-unbacked relationship —
    #: an edge the author drew from reasoning, not from an inventoried fact (the
    #: 11 SQS consumer, the 09 e21 assumption). Rendered dashed with the
    #: ``overlay=unconfirmed`` style token (the same machine-readable channel a
    #: node overlay uses, so ``overlay-legend-coverage`` requires the standard
    #: ``unconfirmed`` Legend line) — the meaning is double-encoded as the dashed
    #: line + the overlay token + the Legend entry. The numeric marker VALUE is
    #: left unchanged (not suffixed with ``[?]``), so the flow-marker hygiene and
    #: ``flow-legend`` checks that key on ``label.strip().isdigit()`` still see a
    #: plain numeric marker. ``False`` emits NOTHING, so a pre-item-18 edge is
    #: byte-identical.
    unconfirmed: bool = False
    exit: tuple[float, float] = (1.0, 0.5)
    entry: tuple[float, float] = (0.0, 0.5)
    # Explicit routing waypoints (model coords) so parallel runs never share a
    # corridor. Each is (x, y).
    points: Sequence[tuple[float, float]] = ()
    #: 1.19.0 (FB-24): where the marker sits along the edge, ``0`` (source end)
    #: to ``1`` (target end). Written as the signed ``x`` of the edge's
    #: ``mxGeometry`` (``2 * label_pos - 1``), which is where draw.io draws the
    #: label. ``None`` (default) writes no ``x``: today's placement, so the
    #: output is byte-identical. The marker de-collision pass may still move a
    #: pinned marker; ``build_diagram(marker_report=)`` lists every move.
    label_pos: float | None = None
    #: 1.22.0 (FB-25, 62, 85): opt-in edge MODE, one of :data:`EDGE_MODES`
    #: (``pull`` / ``return`` / ``loop``). A moded edge is exempt from
    #: ``edge-direction`` and from the ``back-edges`` count (that edge only; an
    #: unmarked edge is judged as before) and needs a Legend line naming the mode
    #: (``edge-mode-legend`` WARNING). Written as the ``edgemode=<mode>`` style
    #: token. ``""`` (default) emits nothing, so existing output is byte-identical.
    mode: str = ""
    #: 1.22.0 (FB-07, 115): a third line style, a DOTTED control / recovery edge
    #: (``dashPattern=1 3``), distinct from ``dashed``, ``peering`` and
    #: ``unconfirmed``. Written as ``edgekind=control``; needs a Legend line naming
    #: ``control`` (``edge-mode-legend``). ``False`` emits nothing.
    control: bool = False
    #: 1.23.0 (FB-21, 37, 43, 84, 105; opt-in): id of a TRUNK group. Edges that
    #: share this id and one endpoint (one source: fan-out; one target: fan-in)
    #: are one bus: a single shared segment at the hub's face centre, then
    #: orthogonal branches. The shared contact is intended, so ``exit-thirds`` /
    #: ``entry-thirds`` count the group once. Written as the ``trunk=<id>`` style
    #: token; ``[A-Za-z0-9_]+`` only. :func:`comb_edges` builds a group for a
    #: hand-pinned diagram. ``""`` (default) emits nothing: byte-identical.
    trunk: str = ""

    def __post_init__(self) -> None:
        if self.trunk and not re.fullmatch(r"[A-Za-z0-9_]+", self.trunk):
            raise ValueError(f"Edge {self.id!r}: trunk id must match [A-Za-z0-9_]+")
        if self.label_pos is not None and not 0.0 <= self.label_pos <= 1.0:
            raise ValueError(
                f"Edge {self.id!r}: label_pos must be within 0..1, got {self.label_pos}"
            )
        if self.mode and self.mode not in EDGE_MODES:
            raise ValueError(
                f"Edge {self.id!r}: mode must be one of {sorted(EDGE_MODES)}, got {self.mode!r}"
            )
        if self.control and (self.peering or self.unconfirmed):
            raise ValueError(f"Edge {self.id!r}: control cannot combine with peering/unconfirmed")


def peering_legs(
    source: str,
    pcx: str,
    target: str,
    *,
    edge_id: str = "pcx",
    marker: str = "peering",
    dashed: bool = True,
) -> list[Edge]:
    """Two labelled peering legs for a HAND-PINNED build (1.13.0, item 5e).

    ``materialize_peerings`` (``rule_engine.layout.peering``) only runs inside
    :func:`~rule_engine.layout.layout`; a builder that composes its own pinned
    geometry (SEP 08 / 10) had to hand-write the ``source → pcx → target`` chain
    and discovered that a bare ``peering=True`` edge rendered an EMPTY label
    (``edge-label`` WARNING). This helper returns the two legs the engine would
    materialize — ``<edge_id>-a`` (``source → pcx``, carrying ``marker``) and
    ``<edge_id>-b`` (``pcx → target``, carrying the word ``peering``) — as plain,
    non-``peering`` :class:`Edge` objects so ``edge-label`` is satisfied and the
    legs carry the marker/label the builder wants. ``source``/``target`` may be
    a node id OR a container id (the boundary-edge path routes a container
    endpoint from its face). ``dashed=True`` keeps the dashed presentation of a
    peering line; the caller supplies contact points / waypoints as it would for
    any pinned edge.
    """
    leg_marker = (marker or "").strip() or "peering"
    return [
        Edge(
            id=f"{edge_id}-a",
            source=source,
            target=pcx,
            marker=leg_marker,
            dashed=dashed,
            peering=False,
        ),
        Edge(
            id=f"{edge_id}-b",
            source=pcx,
            target=target,
            marker="peering",
            dashed=dashed,
            peering=False,
        ),
    ]


#: Caption band under an icon, treated as part of a node's footprint when a
#: trunk branch is checked against obstacles.
_TRUNK_CAPTION_BAND = 30

_Rect = tuple[float, float, float, float]  # x, y, w, h


def _seg_hits_rect(p: tuple[float, float], q: tuple[float, float], r: _Rect) -> bool:
    """An axis-aligned segment ``p``-``q`` enters ``r`` (2px inset, so touching is fine)."""
    x0, y0 = min(p[0], q[0]), min(p[1], q[1])
    x1, y1 = max(p[0], q[0]), max(p[1], q[1])
    rx0, ry0, rx1, ry1 = r[0] + 2, r[1] + 2, r[0] + r[2] - 2, r[1] + r[3] - 2
    return x0 < rx1 and x1 > rx0 and y0 < ry1 and y1 > ry0


def _comb_h(
    hub: _Rect, others: Sequence[_Rect], fan_in: bool, pad: float
) -> list[tuple[tuple[float, float], tuple[float, float], list[tuple[float, float]]]] | str:
    """:func:`comb_routes` for the left-to-right frame; ``pad`` extends every
    SOURCE's right edge (the caption under a bottom exit, in the transposed frame)."""
    hx, hy, hw, hh = hub
    cy = hy + hh / 2
    if fan_in:
        bus = math.floor(hx / GRID) * GRID - STAIR_STEP
        if any(o[0] + o[2] + pad > bus - STAIR_STEP for o in others):
            return "no-room"
    else:
        bus = math.ceil((hx + hw + pad) / GRID) * GRID + STAIR_STEP
        if any(o[0] < bus + STAIR_STEP for o in others):
            return "no-room"
    out: list[tuple[tuple[float, float], tuple[float, float], list[tuple[float, float]]]] = []
    for o in others:
        oy = o[1] + o[3] / 2
        if fan_in:
            start, end = (o[0] + o[2], oy), (hx, cy)
            pts: list[tuple[float, float]] = [] if abs(oy - cy) < 1 else [(bus, oy), (bus, cy)]
        else:
            start, end = (hx + hw, cy), (o[0], oy)
            pts = [] if abs(oy - cy) < 1 else [(bus, cy), (bus, oy)]
        out.append((start, end, pts))
    return out


def comb_routes(
    hub: _Rect,
    others: Sequence[_Rect],
    *,
    fan_in: bool = False,
    vertical: bool = False,
    obstacles: Sequence[_Rect] = (),
) -> list[tuple[tuple[float, float], tuple[float, float], list[tuple[float, float]]]] | str:
    """Geometry of one trunk (1.23.0): ``[(exit, entry, points), ...]`` per ``others``.

    Fan-out (default): every edge leaves the hub's right-face centre, runs the one
    shared straight trunk to a bus ``STAIR_STEP`` right of the hub, rises or drops
    along the bus to its target's row and enters that target's left-face centre.
    Fan-in is the mirror: each source leaves its own right-face centre, runs to a
    bus ``STAIR_STEP`` left of the hub and the shared trunk enters the hub's
    left-face centre. ``vertical=True`` turns the same comb a quarter turn (bottom
    exit, top entry, a horizontal bus), the shape of a north-south diagram; the
    trunk and the branches then start under a source's caption, so the bus is
    placed below it. Rectangles are ``(x, y, w, h)`` icon boxes; ``obstacles``
    (icon boxes, each grown by the caption band) must not be crossed by any leg.
    Returns a reason string instead when the trunk cannot be drawn: ``no-room``
    (an endpoint is not clear of the bus on its side) or ``blocked:<index>`` (a
    leg crosses ``obstacles[index]``). Limits: one trunk per hub face, a straight
    trunk, orthogonal branches only."""

    def flip(r: _Rect) -> _Rect:
        return (r[1], r[0], r[3], r[2])

    def flip_pt(p: tuple[float, float]) -> tuple[float, float]:
        return (p[1], p[0])

    if vertical:
        found = _comb_h(flip(hub), [flip(o) for o in others], fan_in, _TRUNK_CAPTION_BAND)
        if isinstance(found, str):
            return found
        routes = [(flip_pt(a), flip_pt(b), [flip_pt(p) for p in pts]) for a, b, pts in found]
    else:
        found = _comb_h(hub, others, fan_in, 0)
        if isinstance(found, str):
            return found
        routes = found

    def grown(r: _Rect) -> _Rect:
        return (r[0], r[1], r[2], r[3] + _TRUNK_CAPTION_BAND)

    for i, (start, end, pts) in enumerate(routes):
        path = [start, *pts, end]
        # The other branches' endpoints are obstacles too, except this edge's own.
        checks = [(f"blocked:{k}", grown(r)) for k, r in enumerate(obstacles)]
        checks += [(f"blocked:branch{j}", grown(o)) for j, o in enumerate(others) if j != i]
        for reason, box in checks:
            if any(_seg_hits_rect(a, b, box) for a, b in zip(path, path[1:], strict=False)):
                return reason
    return routes


def comb_edges(
    trunk: str,
    hub: Node,
    others: Sequence[Node],
    markers: Sequence[str],
    *,
    fan_in: bool = False,
    vertical: bool = False,
    ids: Sequence[str] | None = None,
    obstacles: Sequence[Node] = (),
    dashed: bool = False,
) -> list[Edge]:
    """The edges of one trunk group (a comb) for a HAND-PINNED build (1.23.0).

    ``hub`` fans out to ``others`` (or, ``fan_in=True``, ``others`` fan in to
    ``hub``); ``vertical=True`` draws the comb top to bottom. Each edge carries ``trunk=<trunk>``, its own ``markers`` entry, and
    the contacts and waypoints :func:`comb_routes` computes from the node
    positions, so the group shares one trunk with no 20/40/60 px contact spread.
    A nested bus is two calls where a branch target of the first is the hub of
    the second. ``ids`` defaults to ``<trunk>-<n>``. ``obstacles`` are the other
    nodes the legs must clear. Raises ``ValueError`` naming the reason when the
    group cannot be drawn (see :func:`comb_routes`); pass the result to
    ``build_diagram(edges=...)`` with ``pinned_ids`` naming the edge ids."""
    if len(markers) != len(others):
        raise ValueError("comb_edges: markers must match others one to one")
    if len(others) < 2:
        raise ValueError("comb_edges: a trunk needs at least two branches")
    if ids is not None and len(ids) != len(others):
        raise ValueError("comb_edges: ids must match others one to one")

    def rect(n: Node) -> _Rect:
        return (n.x, n.y, ICON_SIZE, ICON_SIZE)

    skip = {hub.id, *(o.id for o in others)}
    result = comb_routes(
        rect(hub),
        [rect(o) for o in others],
        fan_in=fan_in,
        vertical=vertical,
        obstacles=[rect(n) for n in obstacles if n.id not in skip],
    )
    if isinstance(result, str):
        raise ValueError(f"comb_edges: trunk {trunk!r} cannot be drawn ({result})")
    out: list[Edge] = []
    for i, (other, (start, end, pts)) in enumerate(zip(others, result, strict=True)):
        src, dst = (other, hub) if fan_in else (hub, other)
        s_box, d_box = rect(src), rect(dst)
        out.append(
            Edge(
                id=ids[i] if ids is not None else f"{trunk}-{i + 1}",
                source=src.id,
                target=dst.id,
                marker=markers[i],
                dashed=dashed,
                exit=((start[0] - s_box[0]) / ICON_SIZE, (start[1] - s_box[1]) / ICON_SIZE),
                entry=((end[0] - d_box[0]) / ICON_SIZE, (end[1] - d_box[1]) / ICON_SIZE),
                points=tuple(pts),
                trunk=trunk,
            )
        )
    return out


@dataclass
class Boundary:
    """A Boundary / Network-Boundary container rectangle."""

    id: str
    label: str
    x: int
    y: int
    w: int
    h: int
    stroke: str = STACK_BOUNDARY_STROKE
    parent: str = "1"
    style: str | None = None  # full style override (e.g. AWS group shape)
    #: The structural kind this box presents (``account`` / ``region`` / ``vpc``
    #: / ``az``), 1.10.7. Drives the conditional Legend (:func:`legend_lines_for`);
    #: ``""`` (the default, every hand-authored builder) keeps the full legend.
    kind: str = ""
    #: The declared container-kind name (one of
    #: :data:`~rule_engine.constants.CONTAINER_KINDS`, e.g. ``peer_account`` /
    #: ``external_cloud`` / ``edge_lane``), 1.13.0 item 15c. When set, the box
    #: style emits a ``kind=<container_kind>`` token that
    #: :func:`~rule_engine.geometry.classify_container_kinds` trusts over the
    #: signature match — disambiguating the accepted signature overlaps (a peer
    #: account from the primary account; a neutral dashed ``external_cloud`` from
    #: a region box). ``""`` (the default) emits no token, so goldens are
    #: byte-identical. This is the container KIND, distinct from the presentation
    #: ``kind`` above (which is legend-only).
    container_kind: str = ""
    #: Optional emphasis (1.20.0, opt-in; FB-23): ``"muted"`` or ``"highlight"``,
    #: see :attr:`Node.emphasis`. A muted box keeps its colours and only gains
    #: ``opacity``; a highlighted box gets a heavier stroke. ``container-style``
    #: judges the box as if the emphasis tokens were absent.
    emphasis: str | None = None
    #: Optional display label for ``emphasis`` (``emphasislabel=<text>``).
    emphasis_label: str | None = None
    #: 1.22.0 (FB-31, FB-41): opt-in markers drawn on the box's top-right
    #: corner, see :attr:`Node.markers`. Empty emits nothing.
    markers: tuple[str, ...] = ()


@dataclass
class Callout:
    """An explanatory text annotation (1.13.0 phase 3, item 14).

    A callout carries prose that will not fit in a short node label
    (diagram-standards → *Overlay Vocabulary → `callout`*). It is a TEXT cell,
    not a node — not counted toward the node budget, its text exempt from the
    node-label caps — carrying ``overlay=callout`` so the linter recognises it
    (``overlay-legend-coverage`` when the Legend documents the term). Builders
    (SEP 01 / 12 / 13) hand-wrote this XML before; ``build_diagram(callouts=…)``
    renders it with the standard text-box padding."""

    id: str
    text: str
    x: int
    y: int
    w: int = 200
    h: int = 60
    #: 1.22.0 (opt-in; FB-35, FB-44, FB-58): word-wrap the text to ``w`` with the
    #: conservative caption advance at ``font_px`` and set the height from the
    #: wrapped line count (``h`` is then a minimum). ``font_px`` ``None`` = 12.
    auto_size: bool = False
    font_px: float | None = None
    #: 1.23.0 (opt-in): the box is a routing obstacle. The cell carries
    #: ``kiroObstacle=1``, is present while the finishing passes run, and
    #: ``edge-crosses-legend`` judges edges against it like a Flow / Legend box.
    #: ``False`` (default) is byte-identical (the cell is added after routing).
    obstacle: bool = False
    #: 1.24.0: the id of the node or container the callout explains. When set the cell carries
    #: ``kiroAnchor=<id>`` so ``callout-anchor-distance`` can measure; ``""`` (default) adds
    #: nothing, so the XML is byte-identical.
    anchor: str = ""


def _wrap_words(line: str, per_line: int) -> list[str]:
    """Greedy word wrap of one line to ``per_line`` characters (a word longer
    than that stays whole on its own line)."""
    out: list[str] = []
    cur = ""
    for word in line.split():
        if cur and len(cur) + 1 + len(word) > per_line:
            out.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    return [*out, cur] if cur or not out else out


def measure_callout(c: Callout) -> tuple[list[str], int]:
    """The wrapped lines and the box height of an ``auto_size`` callout.

    Text width is ``w`` minus the two ``spacing`` pads; the advance is
    :func:`~rule_engine.text_metrics.char_w` and the leading
    ``scaled(16, font_px)``, the same model the Flow / Legend boxes use for a
    measured slide. A callout without ``auto_size`` keeps its lines and ``h``."""
    lines = c.text.split("\n")
    if not c.auto_size:
        return lines, c.h
    px = c.font_px if c.font_px else float(MIN_FONT_SIZE)
    per_line = max(1, int((c.w - 2 * GRID) / char_w(px)))
    wrapped = [w for ln in lines for w in _wrap_words(ln, per_line)]
    height = math.ceil(len(wrapped) * scaled(16, px)) + 2 * GRID
    return wrapped, max(c.h, height)


def callout_cell(c: Callout) -> str:
    """Render a :class:`Callout` as a padded ``overlay=callout`` text cell."""
    lines, height = measure_callout(c)
    value = "&#10;".join(_xml_escape(line) for line in lines)
    style = _TEXT_STYLE + ";overlay=callout"
    if c.obstacle:
        style += ";kiroObstacle=1"
    if c.anchor:
        style += f";kiroAnchor={c.anchor}"
    if c.auto_size and c.font_px:
        style = style.replace(f"fontSize={MIN_FONT_SIZE};", f"fontSize={c.font_px:g};", 1)
    return (
        f'        <mxCell id="{c.id}" value="{value}" style="{_style_attr(style)}" '
        f'vertex="1" parent="1">\n'
        f'          <mxGeometry x="{c.x}" y="{c.y}" width="{c.w}" height="{height}" '
        'as="geometry" />\n'
        "        </mxCell>\n"
    )


# An icon renderer produces the node's mxCell XML. Signature: (node, parent_id).
IconRenderer = Callable[[Node, str], str]


# ---------------------------------------------------------------------------
# Icon renderers
# ---------------------------------------------------------------------------


def builtin_icon(shape_style: str, wrap_caption: bool = True) -> IconRenderer:
    """Renderer for a built-in draw.io stencil node (AWS ``mxgraph.aws4.*``).

    Azure and GCP resolve to **file-path image shapes** (see :func:`image_icon`)
    and OCI to an **embedded stencil** (see :class:`OciStencilIcon`), so this
    built-in-stencil renderer is used by AWS (and any other provider whose icon
    is a genuine built-in ``mxgraph.*`` stencil), not by Azure/GCP/OCI.

    ``shape_style`` is the provider style prefix, e.g.
    ``"shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"``.
    The standard label suffix is appended so every provider's labels match.

    Since 1.10.2, AWS resolves its official SVGs to a **file-path image style**
    (``image;...;image=assets/vendor/aws-icons/...svg``) and feeds that whole
    style here (see ``scripts/build_aws_ha_example.py`` / ``resolve_icon``). Such
    a style is run through :func:`_embed_asset_style`, which inlines the
    ``assets/vendor`` SVG as ``image=data:image/svg+xml,<b64>`` so it renders in
    the draw.io editor and adds the ``iconRef=<path>`` companion — identical
    treatment to :func:`image_icon`. A genuine ``mxgraph.*`` stencil style carries
    no ``image=assets/vendor`` token and is emitted unchanged.

    ``wrap_caption=False`` (1.22.0, opt-in; FB-109) drops a ``whiteSpace=wrap``
    token from ``shape_style`` so the caption is not wrapped at the 78px icon
    width, the same caption model :func:`image_icon` has. The default keeps the
    style verbatim.
    """
    if not wrap_caption:
        shape_style = ";".join(t for t in shape_style.split(";") if t != "whiteSpace=wrap")

    def render(node: Node, parent_id: str) -> str:
        style = _embed_asset_style(f"{shape_style};{_LABEL_STYLE}{overlay_suffix(node)}")
        return (
            f'        <mxCell id="{node.id}" value="{_xml_escape(node.label)}" style="{_style_attr(style)}" '
            f'vertex="1" parent="{parent_id}">\n'
            f'          <mxGeometry x="{node.x}" y="{node.y}" '
            f'width="{ICON_SIZE}" height="{ICON_SIZE}" as="geometry" />\n'
            f"        </mxCell>\n"
        )

    return render


def image_icon(image_path: str) -> IconRenderer:
    """Renderer for a file-path image-shape node (AWS/GCP official icons, Azure azure2).

    ``image_path`` is the icon path a role resolves to. Two shapes are handled so
    the glyph renders in the draw.io **editor**, not only in PNG export:

    * A **repo-relative asset path** under ``assets/vendor/`` (AWS official SVGs,
      GCP official 2025 icons). The draw.io editor cannot resolve a relative
      ``image=<path>`` — its base path is the app, not the ``.drawio`` file — so
      such nodes show blank in the editor. We therefore read the SVG bytes from
      the cwd-relative asset root, base64-encode them, and emit
      ``image=data:image/svg+xml,<b64>`` (the **comma** form draw.io renders,
      matching ``export_raster.inline_local_images`` — *not* ``;base64,``). The
      original path is preserved verbatim in a companion ``iconRef=<path>`` style
      token so every honest-gate that reverse-identifies a role FROM the asset
      path keeps working (draw.io ignores the unknown ``iconRef`` style key).
      If the asset is missing at generation time, the old ``image=<path>`` form
      is kept (never crash) — the asset-paths guard / verifier still flag it.

    * A **draw.io-internal path** (``img/lib/azure2/<category>/<Name>.svg``).
      draw.io ships these inside the app, so they already render in the editor;
      the path is emitted verbatim as ``image=<path>`` and NOT embedded.

    Produces one flat ``image`` cell with the same 78x78 footprint and bottom
    label placement as :func:`builtin_icon`, so file-path providers match the AWS
    reference exactly.
    """

    if ";" in image_path and not image_path.lstrip().startswith("data:"):
        # ``;`` separates style tokens and cannot be escaped: the path would be
        # cut at the first one and the rest read as bogus tokens.
        from rule_engine.layout.base import SpecError

        raise SpecError(
            f"icon path {image_path!r} contains ';', which separates draw.io style "
            "tokens and cannot be escaped; rename the asset file or pass a path "
            "without ';'"
        )
    embedded_image, icon_ref = _embed_asset_image(image_path)

    def render(node: Node, parent_id: str) -> str:
        ref_token = f"iconRef={icon_ref};" if icon_ref else ""
        style = (
            "image;html=1;aspect=fixed;points=[];align=center;"
            f"verticalLabelPosition=bottom;verticalAlign=top;fontSize={MIN_FONT_SIZE};"
            f"labelBackgroundColor={_LABEL_BG};"
            f"{ref_token}image={embedded_image}{overlay_suffix(node)}"
        )
        return (
            f'        <mxCell id="{node.id}" value="{_xml_escape(node.label)}" style="{_style_attr(style)}" '
            f'vertex="1" parent="{parent_id}">\n'
            f'          <mxGeometry x="{node.x}" y="{node.y}" '
            f'width="{ICON_SIZE}" height="{ICON_SIZE}" as="geometry" />\n'
            f"        </mxCell>\n"
        )

    return render


#: Icon-asset roots whose SVGs are embedded as data-URIs so they render in the
#: draw.io editor. A path under one of these is read cwd-relative at generation
#: time; ``img/lib/...`` (azure2, shipped inside draw.io) and any already-inline
#: ``data:`` URI are deliberately excluded.
_EMBEDDABLE_ASSET_PREFIX = "assets/vendor/"

#: Project-owned icons (1.22.0, FB-71), embedded the same way. Unlike the fetched
#: vendor packs these files are committed by the author, so a path that does not
#: exist is a mistake to report (``SpecError``), not an optional pack to skip.
_PROJECT_ICON_PREFIX = "assets/icons/"


def _embed_asset_image(image_path: str) -> tuple[str, str | None]:
    """Return ``(image_token_value, icon_ref)`` for an ``image=`` style value.

    For a repo-relative ``assets/vendor/*`` path that exists cwd-relative (or
    is an engine-bundled asset), returns the ``data:<mime>,<b64>`` (comma form,
    MIME sniffed from the bytes) inline value plus the
    original path as ``icon_ref`` (the honest-gates reverse-identification key).
    For an ``img/lib/...`` draw.io-internal path, an already-inline ``data:``
    URI, or an asset that cannot be read, returns the path unchanged and
    ``icon_ref=None`` so the caller emits the legacy ``image=<path>`` form.
    """
    path = image_path.strip()
    if path.startswith(_PROJECT_ICON_PREFIX):
        asset = locate_asset(path)
        try:
            raw = asset.read_bytes() if asset is not None else None
        except OSError:
            raw = None
        if raw is None:
            from rule_engine.layout.base import SpecError

            raise SpecError(
                f"project icon {path!r} does not exist (looked cwd-relative); "
                "add the file or fix the path"
            )
        b64 = base64.b64encode(raw).decode("ascii")
        return f"data:{sniff_mime(raw, path)},{b64}", path
    if path.startswith("data:") or not path.startswith(_EMBEDDABLE_ASSET_PREFIX):
        return image_path, None
    # The workspace file, else an engine-bundled asset (1.10.12: education).
    asset = locate_asset(path)
    try:
        raw = asset.read_bytes() if asset is not None else None
    except OSError:
        raw = None
    if raw is None:
        # Asset not present at generation time — keep the path form (do not
        # crash); the asset-paths guard / Icon_Verifier still flag it.
        return image_path, None
    b64 = base64.b64encode(raw).decode("ascii")
    # MIME from the bytes (1.10.12): a PNG brand mark inlined as svg+xml
    # renders as a broken image.
    return f"data:{sniff_mime(raw, path)},{b64}", path


# ``image=<path>`` token in a style string (value runs to the next ``;`` or end).
_STYLE_IMAGE_RE = re.compile(r"(?:^|;)image=([^;]+)")


def _embed_asset_style(style: str) -> str:
    """Inline an ``image=assets/vendor/*.svg`` token in a whole style string.

    AWS resolves its official icons to a *file-path image style* and renders it
    through :func:`builtin_icon`, so the embedding must work on a style string,
    not only on a bare path. When ``style`` carries an ``image=assets/vendor/*``
    token whose asset exists cwd-relative, the token value is replaced with the
    ``data:image/svg+xml,<b64>`` comma form and an ``iconRef=<path>;`` companion
    is prepended (unless already present). A style with no embeddable
    ``image=assets/vendor`` token — a genuine ``mxgraph.*`` stencil, an
    ``img/lib/...`` azure2 path, or an already-inline ``data:`` URI — is returned
    unchanged. Idempotent: an already-embedded style carries a ``data:`` value
    that :func:`_embed_asset_image` leaves alone.
    """
    m = _STYLE_IMAGE_RE.search(style or "")
    if not m:
        return style
    value = m.group(1)
    embedded, icon_ref = _embed_asset_image(value)
    if icon_ref is None:
        return style
    new_style = style[: m.start(1)] + embedded + style[m.end(1) :]
    if "iconRef=" not in new_style:
        new_style = f"iconRef={icon_ref};{new_style}"
    return new_style


# --- OCI embedded-stencil renderer ----------------------------------------

#: OCI v24.2 caption typeface. Oracle Sans is not a web font and is rarely
#: installed, so a bare ``fontFamily=Oracle Sans`` falls back to the browser's
#: default SERIF face (every CI raster export). The list keeps it sans-serif.
#: Must stay in sync with the ``fontFamily`` in ``mappings/oci-icons.yaml``.
OCI_FONT_FAMILY = "Oracle Sans,Helvetica,Arial,sans-serif"
#: OCI v24.2 caption colour — Oracle near-black, never red.
OCI_CAPTION_HEX = "#312D2A"

_CELL_RE = re.compile(r"<mxCell\b[^>]*?(?:/>|>.*?</mxCell>)", re.S)
_ID_RE = re.compile(r'\bid="([^"]*)"')
_PARENT_RE = re.compile(r'\bparent="([^"]*)"')
_GEOM_RE = re.compile(r"<mxGeometry\b[^>]*?/>")
# A stencil's baked-in caption cell (Oracle Sans text below the icon).
_CAPTION_MARKERS = ("Oracle Sans", "font-family", "foreignObject")
# The extracted OCI stencils place the top-level group at cell id="2" (parent
# "1"); the icon geometry hangs off it. This is a shape of the current pack.
_OCI_GROUP_CELL_ID = "2"


class OciStencilError(ValueError):
    """Raised when an extracted OCI stencil does not match the expected shape.

    The embedder makes two pack-shape assumptions (fail-honest per asset-packs):
    the top-level group is cell ``id="2"``, and a baked-in caption (when present)
    is detectable by the Oracle-Sans markers. If a refreshed pack breaks either,
    this turns a silent visual defect (leaked caption / mis-scaled icon) into a
    loud generator failure so the pack shape can be re-checked.
    """


def _num(attrs: str, name: str) -> float | None:
    m = re.search(rf'\b{name}="([-0-9.eE]+)"', attrs)
    return float(m.group(1)) if m else None


class _IdAllocator:
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self.n = 0

    def next(self) -> str:
        self.n += 1
        return f"{self.prefix}-g{self.n}"


def _oci_scan_captions(
    cells: list[str], stencil_h: float
) -> tuple[dict[str, str], set[str], float]:
    """Map cell id -> parent id, collect caption subtree ids, find the icon bottom."""
    parent_of: dict[str, str] = {}
    caption_ids: set[str] = set()
    icon_bottom = stencil_h
    for cell in cells:
        m = _ID_RE.search(cell)
        if not m:
            continue
        cid = m.group(1)
        pm = _PARENT_RE.search(cell)
        parent_of[cid] = pm.group(1) if pm else ""
        if "value=" in cell and any(mk in cell for mk in _CAPTION_MARKERS):
            caption_ids.add(cid)
            gm = _GEOM_RE.search(cell)
            if gm:
                cy = _num(gm.group(0), "y")
                if cy is not None:
                    icon_bottom = min(icon_bottom, cy)
    changed = True
    while changed:
        changed = False
        for cid, par in parent_of.items():
            if par in caption_ids and cid not in caption_ids:
                caption_ids.add(cid)
                changed = True
    return parent_of, caption_ids, icon_bottom


def _oci_glyph_bbox(
    cells: list[str], parent_of: dict[str, str], caption_ids: set[str]
) -> tuple[float, float, float, float]:
    """Root-frame bounding box (x0, y0, x1, y1) of the non-caption shape cells."""
    geom_x_of: dict[str, float] = {}
    geom_y_of: dict[str, float] = {}
    for cell in cells:
        m = _ID_RE.search(cell)
        if not m:
            continue
        gm = _GEOM_RE.search(cell)
        geom_x_of[m.group(1)] = (_num(gm.group(0), "x") if gm else None) or 0.0
        geom_y_of[m.group(1)] = (_num(gm.group(0), "y") if gm else None) or 0.0

    def _ancestor_offset(cid: str) -> tuple[float, float]:
        # Sum the offsets of every group STRICTLY ABOVE ``cid`` up to the root
        # (id="2"), which itself is repositioned by the pad below — so the root's
        # own offset is deliberately excluded here.
        ax = ay = 0.0
        seen: set[str] = set()
        cur = parent_of.get(cid, "")
        while cur and cur not in ("0", "1", _OCI_GROUP_CELL_ID) and cur not in seen:
            seen.add(cur)
            ax += geom_x_of.get(cur, 0.0)
            ay += geom_y_of.get(cur, 0.0)
            cur = parent_of.get(cur, "")
        return ax, ay

    gx0 = gy0 = float("inf")
    gx1 = gy1 = float("-inf")
    for cell in cells:
        m = _ID_RE.search(cell)
        if not m or m.group(1) in ("0", "1") or m.group(1) in caption_ids:
            continue
        if "shape=" not in cell and "stencil" not in cell:
            continue
        gm = _GEOM_RE.search(cell)
        if not gm:
            continue
        g = gm.group(0)
        w = _num(g, "width")
        h = _num(g, "height")
        if w is None or h is None:
            continue
        aox, aoy = _ancestor_offset(m.group(1))
        x = (_num(g, "x") or 0.0) + aox
        y = (_num(g, "y") or 0.0) + aoy
        gx0, gy0 = min(gx0, x), min(gy0, y)
        gx1, gy1 = max(gx1, x + w), max(gy1, y + h)
    return gx0, gy0, gx1, gy1


def embed_oci_stencil(
    node_id: str,
    stencil_xml: str,
    stencil_w: float,
    stencil_h: float,
    parent_id: str,
    box: int = ICON_SIZE,
) -> str:
    """Embed one extracted OCI stencil group as ``node_id``'s icon geometry.

    Drops the root cells and the baked-in caption subtree, scales the icon-only
    region uniformly into a ``box`` square, and re-parents the group under
    ``node_id``. Returns the inner glyph cells (to place inside a group node).
    """
    cells = _CELL_RE.findall(stencil_xml)

    # Guard the pack-shape assumption: the top-level group must be id="2".
    cell_ids = {m.group(1) for c in cells if (m := _ID_RE.search(c))}
    if _OCI_GROUP_CELL_ID not in cell_ids:
        raise OciStencilError(
            f"OCI stencil for node {node_id!r} has no group cell "
            f'id="{_OCI_GROUP_CELL_ID}"; the extracted pack shape changed — '
            "re-check scripts/fetch_assets.py stencil extraction."
        )

    parent_of, caption_ids, icon_bottom = _oci_scan_captions(cells, stencil_h)

    # Scale by the GLYPH's real bounding box, not the stencil's declared size.
    # The declared width/height include the baked-in caption (a long caption like
    # "OCI Container Engine for Kubernetes" makes the stencil w=138 even though the
    # glyph itself is ~84x84). Measuring the drawn shape cells (non-caption, with a
    # ``shape=``/``stencil`` geometry) yields the actual glyph extent, so every
    # provider glyph normalizes to the same visual size — matching the reference
    # pack where all service icons share one standardized icon footprint.
    #
    # A shape cell's ``x``/``y`` are RELATIVE to its parent group. Most OCI
    # stencils draw straight under the root (id="2"), so the local coordinate is
    # already the root-frame one; but a few (``object-storage``, ``cdn``) wrap the
    # glyph in an intermediate group offset by ~14px. Measuring those shapes in
    # their LOCAL frame understates the glyph's true left edge, the centering pad
    # then cannot cancel the wrapper's offset, and the glyph renders off-centre
    # from the bottom label — the visible "model-storage" shift (docs/REVIEW.md
    # D16). Accumulating every ancestor group's offset into a root-frame origin
    # first makes the bbox — and thus the pad — correct for a flat OR a nested
    # stencil (the accumulation is a no-op when the root is the only ancestor).
    gx0, gy0, gx1, gy1 = _oci_glyph_bbox(cells, parent_of, caption_ids)

    if gx1 > gx0 and gy1 > gy0:
        icon_w = gx1 - gx0
        icon_h = gy1 - gy0
    else:
        # Fallback to the caption-based estimate if no shape cells were measured.
        # ``icon_bottom`` is the caption's top y, used as a proxy for the icon
        # height (the icon sits above the caption). Guard against a degenerate
        # proxy: a caption sitting near the TOP of the stencil would make
        # ``icon_bottom`` tiny, and ``scale = box / icon_h`` would then blow the
        # glyph far outside the box. Only trust the proxy when it is a plausible
        # fraction of the declared height (>= half); otherwise fall back to the
        # full declared height.
        icon_w = stencil_w
        icon_h = icon_bottom if icon_bottom and icon_bottom >= 0.5 * stencil_h else stencil_h
        gx0 = gy0 = 0.0

    scale = min(box / icon_w, box / icon_h) if icon_w and icon_h else 1.0
    # Center the scaled glyph in the box, accounting for a non-zero bbox origin.
    pad_x = (box - icon_w * scale) / 2.0 - gx0 * scale
    pad_y = (box - icon_h * scale) / 2.0 - gy0 * scale

    alloc = _IdAllocator(node_id)
    id_map: dict[str, str] = {}
    kept: list[str] = []
    for cell in cells:
        m = _ID_RE.search(cell)
        if not m:
            continue
        oid = m.group(1)
        if oid in ("0", "1") or oid in caption_ids:
            continue
        id_map[oid] = alloc.next()
        kept.append(cell)

    def _rescale(cell: str, is_group: bool) -> str:
        def repl(gm: re.Match[str]) -> str:
            attrs = gm.group(0)
            w = _num(attrs, "width")
            h = _num(attrs, "height")
            x = _num(attrs, "x")
            y = _num(attrs, "y")
            out = attrs
            if w is not None:
                out = re.sub(r'\bwidth="[-0-9.eE]+"', f'width="{w * scale:.3f}"', out)
            if h is not None:
                out = re.sub(r'\bheight="[-0-9.eE]+"', f'height="{h * scale:.3f}"', out)
            if is_group:
                if re.search(r'\bx="', out):
                    out = re.sub(r'\bx="[-0-9.eE]+"', f'x="{pad_x:.3f}"', out)
                else:
                    out = out.replace("<mxGeometry", f'<mxGeometry x="{pad_x:.3f}"', 1)
                if re.search(r'\by="', out):
                    out = re.sub(r'\by="[-0-9.eE]+"', f'y="{pad_y:.3f}"', out)
                else:
                    out = out.replace("<mxGeometry", f'<mxGeometry y="{pad_y:.3f}"', 1)
            else:
                if x is not None:
                    out = re.sub(r'\bx="[-0-9.eE]+"', f'x="{x * scale:.3f}"', out)
                if y is not None:
                    out = re.sub(r'\by="[-0-9.eE]+"', f'y="{y * scale:.3f}"', out)
            return out

        return _GEOM_RE.sub(repl, cell, count=1)

    out: list[str] = []
    for cell in kept:
        oid = cast(re.Match[str], _ID_RE.search(cell)).group(1)
        new_id = id_map[oid]
        pm = _PARENT_RE.search(cell)
        old_parent = pm.group(1) if pm else "1"
        new_parent = parent_id if old_parent in ("0", "1") else id_map.get(old_parent, parent_id)
        cell2 = _ID_RE.sub(f'id="{new_id}"', cell, count=1)
        if _PARENT_RE.search(cell2):
            cell2 = _PARENT_RE.sub(f'parent="{new_parent}"', cell2, count=1)
        else:
            cell2 = cell2.replace("<mxCell", f'<mxCell parent="{new_parent}"', 1)
        if oid == "2":
            cell2 = re.sub(r'\bvalue="[^"]*"', 'value=""', cell2, count=1)
        cell2 = _rescale(cell2, is_group=(oid == "2"))
        out.append(cell2)
    return "".join(out)


class OciStencilIcon:
    """Renderer for an OCI node whose glyph is an embedded stencil group.

    ``stencils`` maps a slug -> ``{"w", "h", "xml"}`` (as produced by
    ``scripts/fetch_assets.py``). ``brand_hex`` is the profile's brand anchor
    (kept for the Icon Resolver contract); the node CAPTION uses the OCI v24.2
    text style — ``OCI_FONT_FAMILY`` in ``caption_hex`` (Oracle near-black
    ``#312D2A``), never red: red on a diagram means blocked/missing/disabled
    (Legend), and the v24.2 guide never sets captions in red (docs/REVIEW.md D17).
    """

    def __init__(
        self,
        stencils: dict[str, Any],
        slug: str,
        brand_hex: str = "#F80000",
        caption_hex: str = OCI_CAPTION_HEX,
    ):
        if slug not in stencils:
            raise KeyError(f"OCI stencil slug {slug!r} not found in extracted pack")
        self.entry = stencils[slug]
        self.slug = slug
        self.brand_hex = brand_hex
        self.caption_hex = caption_hex

    def __call__(self, node: Node, parent_id: str) -> str:
        gw = float(self.entry.get("w") or ICON_SIZE)
        gh = float(self.entry.get("h") or ICON_SIZE)
        style = (
            "group;html=1;fillColor=none;strokeColor=none;"
            f"{_LABEL_STYLE};fontFamily={OCI_FONT_FAMILY};"
            f"fontColor={self.caption_hex};"
            f"ociSlug={self.slug}{overlay_suffix(node)}"
        )
        container = (
            f'        <mxCell id="{node.id}" value="{_xml_escape(node.label)}" style="{_style_attr(style)}" '
            f'vertex="1" connectable="1" parent="{parent_id}">\n'
            f'          <mxGeometry x="{node.x}" y="{node.y}" '
            f'width="{ICON_SIZE}" height="{ICON_SIZE}" as="geometry" />\n'
            f"        </mxCell>\n"
        )
        glyph = embed_oci_stencil(node.id, self.entry["xml"], gw, gh, node.id, ICON_SIZE)
        return container + "          " + glyph + "\n"


# ---------------------------------------------------------------------------
# Cell builders
# ---------------------------------------------------------------------------


def title_cell(
    text: str,
    x: int = 40,
    y: int = 20,
    w: int = 900,
    hidden: bool = False,
    font_px: float | None = None,
) -> str:
    # ``hidden`` (1.20.0, slide ``title: metadata``): ``visible="0"`` keeps the
    # title in the file for ``title-versioned`` but draws and measures nothing.
    vis = ' visible="0"' if hidden else ""
    # ``font_px`` (1.22.0, slide ``title_px``): a larger title grows its cell.
    size = 16 if font_px is None else f"{font_px:g}"
    height = 30 if font_px is None else max(30, math.ceil(font_px * 1.8 / GRID) * GRID)
    return (
        f'        <mxCell id="title" value="{_xml_escape(text)}" '
        'style="text;html=1;strokeColor=none;fillColor=none;align=left;'
        f'verticalAlign=middle;fontSize={size};fontStyle=1" vertex="1"{vis} parent="1">\n'
        f'          <mxGeometry x="{x}" y="{y}" width="{w}" height="{height}" as="geometry" />\n'
        "        </mxCell>\n"
    )


#: Presentation ``Boundary.kind`` -> declared container kind, used only when a
#: style override would otherwise hide the box from the container parser.
_PRESENTATION_TO_CONTAINER_KIND = {
    "account": "boundary",
    "vpc": "network_boundary",
    "region": "region",
    "az": "availability_domain",
}


def _is_container_style(cell_id: str, style: str) -> bool:
    from rule_engine.constants import is_boundary_container_style

    return is_boundary_container_style(cell_id, style)


def _boundary_style(b: Boundary) -> str:
    base = b.style or (
        "rounded=0;whiteSpace=wrap;html=1;dashed=1;dashPattern=8 4;"
        f"strokeColor={b.stroke};fillColor=none;verticalAlign=top;"
        f"fontColor={b.stroke};fontSize=12"
    )
    # 1.13.0 item 15c: carry an explicit container-kind disambiguation token when
    # the builder declared one. ``container_kind=""`` (the default) adds nothing,
    # so every shipped golden is byte-identical.
    if "kind=" not in base:
        if b.container_kind:
            base = f"{base};kind={b.container_kind}"
        elif b.style is not None and not _is_container_style(b.id, base):
            # 1.22.0: an overridden style (a recoloured AZ, a filled region)
            # can lose the dashed-borderless signature the parser recognises a
            # container by, and its members would then be read as top-level
            # nodes. Carry the declared structural kind so the identity survives.
            declared = _PRESENTATION_TO_CONTAINER_KIND.get(b.kind)
            if declared:
                base = f"{base};kind={declared}"
    return base + emphasis_suffix(b)


def _set_style_token(style: str, key: str, value: str) -> str:
    parts = [p for p in style.split(";") if p and not p.startswith(f"{key}=")]
    parts.append(f"{key}={value}")
    return ";".join(parts)


def _clear_container_captions(
    boundaries: Sequence[Boundary],
    nodes: Sequence[Node],
    edges: Sequence[Edge],
    max_wrap: int = 0,
) -> list[Boundary]:
    """Move a container caption off any vertical edge leg that would cut it.

    A draw.io group draws its caption inside its own top edge. A top entry into a
    node near a container's left (or centre) drops straight through that strip,
    and when the caption text sits on the drop column the line slices the words
    — the ``vpc-primary …`` caption on every HA landscape whose VPC caption is
    left-aligned (AWS, OCI). Geometry is fixed by the layout engine, so the
    CAPTION moves instead: to the nearest grid slot no leg passes through,
    expressed as ``align=left;spacingLeft=N``. A caption that is already clear
    is left byte-identical. ``edge-crosses-container-label`` is the check.

    ``max_wrap`` (1.13.0 L5, default 0 = off) enables an N-line **wrap** fallback
    for the dense case a single-line shift cannot solve: cutting legs bracket the
    text so no slide of the full line clears them (SEP 08 ``peer-ext``). When a
    shift fails, the caption is wrapped onto the smallest ``N`` in ``2..max_wrap``
    whose LONGEST line can be placed clear (at its left anchor or a shift), and
    that wrapped label + anchor is emitted. 0 leaves every caption byte-identical.
    """
    from rule_engine.geometry import (
        Box,
        free_caption_x0,
        vertical_caption_cuts,
    )
    from rule_engine.geometry.captions import CONTAINER_LABEL_BAND, caption_placement

    boxes = {n.id: Box(n.id, n.x, n.y, ICON_SIZE, ICON_SIZE) for n in nodes}
    polylines = []
    for e in edges:
        s, t = boxes.get(e.source), boxes.get(e.target)
        if s is None or t is None:
            continue
        pl: list[tuple[float, float]] = [(s.x + e.exit[0] * s.w, s.y + e.exit[1] * s.h)]
        pl += [(p[0], p[1]) for p in e.points]
        pl.append((t.x + e.entry[0] * t.w, t.y + e.entry[1] * t.h))
        polylines.append(pl)
    out: list[Boundary] = []
    for b in boundaries:
        style = _boundary_style(b)
        box = Box(b.id, b.x, b.y, b.w, b.h)
        placement = caption_placement(style)
        if placement in ("rotated", "middle"):
            # A rotated caption runs up an edge and a middle one sits mid-box:
            # no top strip, no horizontal slot to shift.
            out.append(b)
            continue
        # A bottom caption hangs from the box bottom: judge the legs through that strip.
        strip = (
            Box(b.id, b.x, b.y + b.h - CONTAINER_LABEL_BAND, b.w, b.h)
            if placement == "bottom"
            else box
        )
        cuts = vertical_caption_cuts(polylines, strip)
        x0 = free_caption_x0(b.label, style, box, cuts)
        if x0 is not None:
            spacing = 2  # draw.io default label spacing, added to spacingLeft
            new = _set_style_token(style, "align", "left")
            new = _set_style_token(new, "spacingLeft", str(int(round(x0 - b.x - spacing))))
            out.append(
                Boundary(
                    b.id,
                    b.label,
                    b.x,
                    b.y,
                    b.w,
                    b.h,
                    b.stroke,
                    b.parent,
                    new,
                    b.kind,
                    markers=b.markers,
                )
            )
            continue
        # A single-line shift could not clear the legs. Try an N-line wrap
        # (1.13.0 L5) when enabled and the caption is actually cut.
        if max_wrap >= 2 and cuts and _single_line_cut(b.label, style, box, cuts):
            wrapped_b = _wrap_caption_clear(b, style, box, cuts, max_wrap)
            if wrapped_b is not None:
                out.append(wrapped_b)
                continue
        out.append(b)
    return out


def _single_line_cut(label: str, style: str, box, cuts) -> bool:
    """Whether the one-line caption text extent is cut by any leg in ``cuts``."""
    from rule_engine.geometry import _CAPTION_CLEARANCE, caption_text_extent

    tx0, tx1 = caption_text_extent(label, style, box)
    return any(tx0 - _CAPTION_CLEARANCE < cx < tx1 + _CAPTION_CLEARANCE for cx in cuts)


def _wrap_caption_clear(b: Boundary, style: str, box, cuts, max_wrap: int):
    """Return a ``Boundary`` whose caption is wrapped onto the smallest ``N`` in
    ``2..max_wrap`` that clears every ``cuts`` leg, or ``None`` if none does."""
    from rule_engine.geometry import (
        _CAPTION_CLEARANCE,
        caption_text_extent,
        free_caption_x0,
    )

    def clears(x0: float, text_w: float) -> bool:
        x1 = x0 + text_w
        return all(not (x0 - _CAPTION_CLEARANCE < cx < x1 + _CAPTION_CLEARANCE) for cx in cuts)

    for n in range(2, max_wrap + 1):
        wrapped = _wrap_caption_n_lines(b.label, n)
        if wrapped is None:
            continue
        # The longest line decides clearance; its extent is what the crossing
        # check now measures (geometry.caption_text_extent -> longest <br> line).
        lx0, lx1 = caption_text_extent(wrapped, style, box)
        text_w = lx1 - lx0
        place = lx0 if clears(lx0, text_w) else free_caption_x0(wrapped, style, box, cuts)
        if place is None or not clears(place, text_w):
            continue
        spacing = 2
        new = _set_style_token(style, "align", "left")
        new = _set_style_token(new, "spacingLeft", str(int(round(place - b.x - spacing))))
        return Boundary(
            b.id, wrapped, b.x, b.y, b.w, b.h, b.stroke, b.parent, new, b.kind, markers=b.markers
        )
    return None


def _wrap_caption_two_lines(label: str) -> str | None:
    """Split a one-line caption at the space nearest its middle (``<br>``)."""
    if "<br" in label or " " not in label.strip():
        return None
    words = label.split(" ")
    best = None
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        cost = max(len(a), len(b))
        if best is None or cost < best[0]:
            best = (cost, f"{a}<br>{b}")
    return best[1] if best else None


def _wrap_caption_n_lines(label: str, n: int) -> str | None:
    """Balance a one-line caption onto exactly ``n`` lines (``<br>`` joined).

    Greedy fill against an even per-line character budget, minimising the
    longest line — the metric that decides whether a wrapped caption's text
    clears a cutting leg (1.13.0 L5). ``None`` when the label cannot be split
    (already multi-line, no spaces, or fewer words than lines)."""
    import math

    if n < 2 or "<br" in label or " " not in label.strip():
        return None
    words = label.split(" ")
    if len(words) < n:
        return None
    budget = math.ceil(len(label) / n)
    lines: list[str] = []
    cur = ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > budget and len(lines) < n - 1:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    if len(lines) < 2:
        return None
    return "<br>".join(lines)


def fit_boundary_captions(
    boundaries: Sequence[Boundary],
    nodes: Sequence[Node],
    edges: Sequence[Edge],
    legend_x: int | None = None,
) -> list[Boundary]:
    """Make every boundary hold its caption (1.10.12 WS6, C4) — builder side.

    The layout engine sizes containers to their captions itself
    (``layout.place.fit_container_captions``); this pass covers geometry that
    did not come from ``layout()`` (a hand-placed context diagram, SEP 01) and
    is a no-op on engine output. For each boundary whose caption
    (:func:`rule_engine.geometry.container_caption_need`) is wider than the box,
    innermost first:

    1. **grow right** by the missing width when the added strip is free: no
       node icon or caption, no boundary other than an ancestor, no edge whose
       two ends are both outside the box, and clear of a right-margin
       Flow/Legend at ``legend_x``; ancestors grow with it when needed and they
       pass the same test;
    2. else **wrap** the caption onto two lines (``<br>`` at the space nearest
       the middle) when the two lines fit the box;
    3. else leave it (``container-caption-overflow`` reports it).
    """
    from rule_engine.geometry import (
        Box,
        caption_lines,
        container_caption_need,
    )
    from rule_engine.geometry.captions import side_caption_box

    out = list(boundaries)
    # (icon box, [icon box, caption box]) per node. A node whose icon lies
    # INSIDE the boundary being grown is one of its own members: growing the
    # box over the member's own caption overhang is exactly what makes room,
    # so only NON-member nodes block the strip (1.13.0: SEP 01, +115px, whose
    # member caption overhung the right border and blocked every growth).
    blocks = []
    for n in nodes:
        icon = Box(n.id, n.x, n.y, ICON_SIZE, ICON_SIZE)
        boxes = [icon]
        if caption_lines(n.label):
            boxes.append(side_caption_box(icon, n.label, n.label_side))
        blocks.append((icon, boxes))
    pos = {n.id: (n.x, n.y) for n in nodes}

    def _box(b: Boundary) -> Box:
        return Box(b.id, b.x, b.y, b.w, b.h)

    def _inside(p, b: Boundary) -> bool:
        return b.x <= p[0] <= b.x + b.w and b.y <= p[1] <= b.y + b.h

    def _hits(a: Box, c: Box) -> bool:
        return a.x < c.right and c.x < a.right and a.y < c.bottom and c.y < a.bottom

    def _encloses(a: Boundary, b: Boundary) -> bool:
        return (
            a.id != b.id
            and a.x <= b.x
            and a.y <= b.y
            and b.x + b.w <= a.x + a.w
            and b.y + b.h <= a.y + a.h
        )

    def _strip_free(k: int, new_right: int) -> bool:
        b = out[k]
        if new_right <= b.x + b.w:
            return True
        strip = Box("s", b.x + b.w, b.y, new_right - (b.x + b.w), b.h)
        if legend_x is not None and new_right + GRID > legend_x:
            return False
        for icon, boxes in blocks:
            member = (
                b.x <= icon.x
                and icon.right <= b.x + b.w
                and b.y <= icon.y
                and icon.bottom <= b.y + b.h
            )
            if not member and any(_hits(strip, o) for o in boxes):
                return False
        for j, o in enumerate(out):
            if j != k and not _encloses(o, b) and _hits(strip, _box(o)):
                return False
        for e in edges:
            s, t = pos.get(e.source), pos.get(e.target)
            if s is None or t is None:
                continue
            sc = (s[0] + ICON_SIZE / 2, s[1] + ICON_SIZE / 2)
            tc = (t[0] + ICON_SIZE / 2, t[1] + ICON_SIZE / 2)
            if _inside(sc, b) or _inside(tc, b):
                continue
            pts = [sc] + [tuple(p) for p in e.points] + [tc]
            for p, q in zip(pts, pts[1:], strict=False):
                seg = Box(
                    "e",
                    min(p[0], q[0]),
                    min(p[1], q[1]),
                    max(abs(q[0] - p[0]), 1),
                    max(abs(q[1] - p[1]), 1),
                )
                if _hits(strip, seg):
                    return False
        return True

    order = sorted(range(len(out)), key=lambda i: out[i].w * out[i].h)
    for k in order:
        b = out[k]
        need = container_caption_need(b.label, _boundary_style(b))
        if need <= b.w:
            continue
        new_right = b.x + int(-(-need // GRID) * GRID)
        chain = [k] + [j for j in order if _encloses(out[j], b)]
        plan = {}
        ok = True
        right = new_right
        for j in chain:
            box = out[j]
            target = max(box.x + box.w, right + (0 if j == k else CONTAINER_PAD))
            if not _strip_free(j, target):
                ok = False
                break
            plan[j] = target
            right = target
        if ok:
            for j, target in plan.items():
                o = out[j]
                out[j] = replace(o, w=int(target - o.x))
            continue
        # Wrap fallback: prefer the ``<provider> account / <region>`` break
        # after the slash, then the balanced space break. The fit test is
        # container_caption_need, which includes the style's spacingLeft.
        style = _boundary_style(b)
        if "html=1" not in style:
            continue
        for wrapped in (_wrap_caption_at_slash(b.label), _wrap_caption_two_lines(b.label)):
            if wrapped and container_caption_need(wrapped, style) <= b.w:
                out[k] = replace(b, label=wrapped)
                break
    return out


def _wrap_caption_at_slash(label: str) -> str | None:
    """Split a one-line caption after its first `` / `` (``a /<br>b``), or None.

    The boundary captions read ``<provider> account / <region>``; breaking after
    the slash keeps the account id and the region on their own lines (1.13.0)."""
    if "<br" in label or " / " not in label:
        return None
    a, b = label.split(" / ", 1)
    if not a.strip() or not b.strip():
        return None
    return f"{a} /<br>{b}"


def _wrap_node_captions(
    nodes: Sequence[Node],
    boundaries: Sequence[Boundary],
    max_lines: int,
    band_groups: Sequence[tuple[str, Sequence[str]]] = (),
) -> list[Node]:
    """Wrap a node label wider than its enclosing boundary onto <= ``max_lines``
    lines (1.13.0 phase 3, item 7b).

    A node whose single-line caption (``text_metrics.caption_text_width``) runs
    past the tightest boundary that geometrically holds its icon is re-labelled
    with the fewest ``<br>`` lines (2..``max_lines``) whose LONGEST line fits the
    box; a label that already wraps, has no spaces, or cannot be split is left
    unchanged. Pure presentation — the icon box and every coordinate are
    untouched — so a diagram whose captions all fit is byte-identical."""
    from rule_engine.text_metrics import caption_text_width

    label_font = font_px_of(_LABEL_STYLE)
    # 1.21.0 (consolidated item 10): a band-group box is a holder too. Its width
    # before caption growth is the member icon span plus a pad each side, so a
    # caption wider than that wraps instead of printing across the group box.
    group_w: dict[str, float] = {}
    by_id = {n.id: n for n in nodes}
    for _label, members in band_groups:
        ms = [by_id[m] for m in members if m in by_id]
        if ms:
            w_g = max(m.x for m in ms) + ICON_SIZE - min(m.x for m in ms) + 2 * _BAND_GROUP_PAD
            for m in ms:
                group_w[m.id] = min(group_w.get(m.id, w_g), w_g)

    def _holder_width(n: Node) -> float | None:
        holders = [
            b
            for b in boundaries
            if b.x <= n.x
            and n.x + ICON_SIZE <= b.x + b.w
            and b.y <= n.y
            and n.y + ICON_SIZE <= b.y + b.h
        ]
        widths: list[float] = [b.w for b in holders]
        if n.id in group_w:
            widths.append(group_w[n.id])
        return min(widths) if widths else None

    out: list[Node] = []
    for n in nodes:
        w = _holder_width(n)
        label = n.label or ""
        if (
            w is None
            or "<br" in label
            or " " not in label.strip()
            or caption_text_width(label, font_px=label_font) <= w
        ):
            out.append(n)
            continue
        wrapped = None
        for k in range(2, max_lines + 1):
            cand = _wrap_caption_n_lines(label, k)
            if cand is None:
                continue
            longest = max(caption_text_width(ln, font_px=label_font) for ln in cand.split("<br>"))
            if longest <= w:
                wrapped = cand
                break
        out.append(replace(n, label=wrapped) if wrapped else n)
    return out


def _local_background(n: Node, boundaries: Sequence[Boundary]) -> str:
    """The fill of the innermost FILLED container holding ``n`` (else white)."""
    best: Boundary | None = None
    for b in boundaries:
        if not (
            b.x <= n.x
            and n.x + ICON_SIZE <= b.x + b.w
            and b.y <= n.y
            and n.y + ICON_SIZE <= b.y + b.h
        ):
            continue
        m = re.search(r"(?:^|;)fillColor=(#[0-9A-Fa-f]{6})", _boundary_style(b))
        if m and (best is None or b.w * b.h < best.w * best.h):
            best = b
    if best is None:
        return "#FFFFFF"
    return cast(
        re.Match[str], re.search(r"(?:^|;)fillColor=(#[0-9A-Fa-f]{6})", _boundary_style(best))
    ).group(1)


def boundary_cell(b: Boundary) -> str:
    style = _boundary_style(b)
    return (
        f'        <mxCell id="{b.id}" value="{_xml_escape(b.label)}" style="{_style_attr(style)}" '
        f'vertex="1" parent="{b.parent}">\n'
        f'          <mxGeometry x="{b.x}" y="{b.y}" width="{b.w}" height="{b.h}" as="geometry" />\n'
        "        </mxCell>\n"
    )


def container_style(kind: str, provider: str, *, with_kind_token: bool = True) -> str:
    """Return the draw.io style string for container ``kind`` on ``provider``
    (1.13.0 item 15a).

    A thin, public convenience wrapper over
    :func:`rule_engine.icon_resolver.resolve_container` so a builder need not
    import ``icon_resolver`` and reach into its ``{"style_string": ...}`` dict to
    draw a ``peer_account`` / ``external_cloud`` / ``edge_lane`` band. The style
    is read from the BUNDLED mapping (plus any ``mappings/local`` overlay), never
    a stale workspace top-level copy, so the newer container kinds resolve even
    in a workspace whose own ``mappings/<provider>-icons.yaml`` predates them.

    When ``with_kind_token`` is True (the default) the returned style carries an
    explicit ``kind=<kind>`` token (item 15c) so
    :func:`rule_engine.geometry.classify_container_kinds` recognises the box
    unambiguously — a ``peer_account`` is not mistaken for the primary account,
    and a neutral dashed ``external_cloud`` / ``edge_lane`` is not mistaken for a
    region box. Pass it through :class:`Boundary` ``container_kind`` for the same
    effect in a `build_diagram` build. ``kind`` must be a member of
    :data:`~rule_engine.constants.CONTAINER_KINDS`; an unknown kind or a provider
    that declares no style raises the underlying
    :class:`~rule_engine.icon_resolver.IconResolverError`."""
    from rule_engine import icon_resolver

    style = icon_resolver.resolve_container(kind, provider)["style_string"]
    if with_kind_token and "kind=" not in style:
        style = f"{style};kind={kind}"
    return style


#: Light-grey logical-group box style (1.11.0 WS2): a named context group drawn
#: BEHIND the nodes, caption top-left, no fill (so icons and edges show through).
_FLOW_GROUP_STYLE = (
    "rounded=1;whiteSpace=wrap;html=1;dashed=0;strokeColor=#9AA5B1;"
    "fillColor=none;verticalAlign=top;align=left;fontColor=#5A6B7B;fontSize=12;"
    "spacingLeft=6;spacingTop=4"
)
#: padding (px) from the member bbox to the group box edge, and the caption band.
_FLOW_GROUP_PAD = 16
_FLOW_GROUP_CAPTION = 22
#: ``spacingLeft`` of :data:`_FLOW_GROUP_STYLE` (the caption's left inset).
_FLOW_GROUP_SPACING_LEFT = 6


def flow_group_cells(
    groups: Sequence[tuple[str, Sequence[str]]],
    nodes: Sequence[Node],
) -> str:
    """Emit one grey box per logical group (1.11.0 WS2), sized to enclose its
    named member nodes' footprints plus a caption band. Members not present are
    skipped; a group with no present member draws nothing. Pure presentation —
    no node is moved. Returns '' when ``groups`` is empty (byte-inert)."""
    if not groups:
        return ""
    from rule_engine.geometry import caption_band
    from rule_engine.text_metrics import caption_text_width

    pos = {n.id: n for n in nodes}
    node_font = font_px_of(_LABEL_STYLE)
    group_font = font_px_of(_FLOW_GROUP_STYLE)
    out: list[str] = []
    for gi, (label, members) in enumerate(groups):
        boxes = [pos[m] for m in members if m in pos]
        if not boxes:
            continue
        x0 = min(n.x for n in boxes) - _FLOW_GROUP_PAD
        y0 = min(n.y for n in boxes) - _FLOW_GROUP_PAD - _FLOW_GROUP_CAPTION
        x1: float = max(n.x + ICON_SIZE for n in boxes) + _FLOW_GROUP_PAD
        y1 = (
            max(n.y + ICON_SIZE + caption_band(n.label, font_px=node_font) for n in boxes)
            + _FLOW_GROUP_PAD
        )
        # 1.13.0: never narrower than its caption (spacingLeft 6 + text + pads),
        # so a one-member group does not truncate or overflow its name.
        x1 = max(
            x1,
            x0
            + caption_text_width(label, font_px=group_font)
            + _FLOW_GROUP_SPACING_LEFT
            + 2 * _FLOW_GROUP_PAD,
        )
        out.append(
            f'        <mxCell id="flowgroup-{gi}" value="{_xml_escape(label)}" '
            f'style="{_FLOW_GROUP_STYLE}" vertex="1" parent="1">\n'
            f'          <mxGeometry x="{int(x0)}" y="{int(y0)}" '
            f'width="{int(x1 - x0)}" height="{int(y1 - y0)}" as="geometry" />\n'
            "        </mxCell>\n"
        )
    return "".join(out)


#: 1.13.0 (regional-band): caption band height for a band group box. A band
#: group is a horizontal row, so it reserves a taller caption strip than the
#: decorative flow group and is sized to show the FULL caption (never
#: truncated) — the member bbox or the caption text width, whichever is wider.
_BAND_GROUP_PAD = 20
_BAND_GROUP_CAPTION = 28


def _caption_half(label: str | None, font_px: float) -> float:
    """Half the width of the widest line of a node caption."""
    from rule_engine.text_metrics import caption_text_width

    lines = (label or "").split("<br>")
    return max(caption_text_width(ln, font_px=font_px) for ln in lines) / 2


def _readable_caption_style(style: str) -> str:
    """Darken a group style's ``fontColor`` to >= 4.5:1 on its backdrop (1.21.0).

    The stroke keeps the brand colour; only the caption text moves (the same
    rule the container styles follow). The backdrop is the style's concrete
    ``fillColor``, else white. A style with no ``fontColor``, an unparsable
    colour or a passing colour is returned unchanged (byte-inert)."""
    from rule_engine.contrast import darken_to_contrast, parse_color

    tokens = dict(t.split("=", 1) for t in style.split(";") if "=" in t)
    font = tokens.get("fontColor")
    if not font or parse_color(font) is None:
        return style
    backdrop = parse_color(tokens.get("fillColor")) or (255, 255, 255)
    fixed = darken_to_contrast(font, backdrop)
    return style if fixed == font else style.replace(f"fontColor={font}", f"fontColor={fixed}", 1)


def band_group_cells(
    groups: Sequence[tuple[str, Sequence[str]]],
    nodes: Sequence[Node],
    styles: dict | None = None,
    boundaries: Sequence[Boundary] = (),
) -> str:
    """Emit one captioned boundary box per band group (1.13.0, regional-band).

    Sized to enclose its named member nodes' footprints PLUS enough width to
    show the full caption (never truncated) — unlike :func:`flow_group_cells`,
    whose box is the member bbox and whose multi-word caption truncates on a
    narrow run. ``styles`` maps ``group_id`` → draw.io style (from
    ``DiagramSpec.band_group_styles``); a group with no style falls back to the
    generic flow-group style. Members not present are skipped; a group with no
    present member draws nothing. Pure presentation — no node is moved. Returns
    '' when ``groups`` is empty (byte-inert).

    ``boundaries`` (1.24.0): the box is kept inside the tightest boundary that
    holds all its members, one grid step in from each side. Caption growth
    (member captions, the group caption) could otherwise push it past the
    region box, a ``container-overlap`` / ``container-padding`` ERROR. A box
    already inside that margin is unchanged (byte-inert)."""
    if not groups:
        return ""
    from rule_engine.geometry import GRID, caption_band
    from rule_engine.text_metrics import caption_text_width

    pos = {n.id: n for n in nodes}
    styles = styles or {}
    node_font = font_px_of(_LABEL_STYLE)
    out: list[str] = []
    for gi, (label, members) in enumerate(groups):
        boxes = [pos[m] for m in members if m in pos]
        if not boxes:
            continue
        style = styles.get(f"bandgroup-{gi}") or styles.get(label) or _FLOW_GROUP_STYLE
        style = _readable_caption_style(style)
        # 1.21.0 (item 10): the box also encloses each member's caption at its
        # real width (centred under the icon), so a caption wider than its icon
        # no longer pokes out (lint ``caption-outside-container``).
        span_l = [min(n.x, n.x + ICON_SIZE / 2 - _caption_half(n.label, node_font)) for n in boxes]
        span_r = [
            max(n.x + ICON_SIZE, n.x + ICON_SIZE / 2 + _caption_half(n.label, node_font))
            for n in boxes
        ]
        x0 = min(span_l) - _BAND_GROUP_PAD
        y0 = min(n.y for n in boxes) - _BAND_GROUP_PAD - _BAND_GROUP_CAPTION
        x1: float = max(span_r) + _BAND_GROUP_PAD
        y1 = (
            max(n.y + ICON_SIZE + caption_band(n.label, font_px=node_font) for n in boxes)
            + _BAND_GROUP_PAD
        )
        # Never truncate the caption: widen the box to the right so the full
        # caption text fits within it (the band group's whole purpose over a
        # decorative flow group).
        caption_w = caption_text_width(label, font_px=font_px_of(style)) + 2 * _BAND_GROUP_PAD
        if caption_w > (x1 - x0):
            x1 = x0 + caption_w
        # 1.27.0: snap every border OUTWARD to the grid (left/top floor, right/
        # bottom ceil), so a group never shrinks below its member or caption
        # need and its borders sit on the same grid as the edge corridors
        # (``int()`` of a caption-widened width left them 1-9 px off the grid,
        # where a corridor read as riding the border).
        raw_y0, raw_y1 = y0, y1
        x0, y0 = math.floor(x0 / GRID) * GRID, math.floor(y0 / GRID) * GRID
        x1, y1 = math.ceil(x1 / GRID) * GRID, math.ceil(y1 / GRID) * GRID
        holders = [
            b
            for b in boundaries
            if all(
                b.x <= n.x and n.x + ICON_SIZE <= b.x + b.w and b.y <= n.y <= b.y + b.h
                for n in boxes
            )
        ]
        if holders:
            # One grid step inside the holder wins over the grid (the holder's
            # own borders need not be on it), but never below the member need.
            tight = min(holders, key=lambda b: b.w * b.h)
            x0 = max(x0, tight.x + GRID)
            x1 = min(x1, tight.x + tight.w - GRID)
            y0 = max(y0, min(tight.y + GRID, math.ceil(raw_y0)))
            y1 = min(y1, max(tight.y + tight.h - GRID, math.ceil(raw_y1)))
        out.append(
            f'        <mxCell id="bandgroup-{gi}" value="{_xml_escape(label)}" '
            f'style="{_style_attr(style)}" vertex="1" parent="1">\n'
            f'          <mxGeometry x="{int(x0)}" y="{int(y0)}" '
            f'width="{int(x1 - x0)}" height="{int(y1 - y0)}" as="geometry" />\n'
            "        </mxCell>\n"
        )
    return "".join(out)


def _orthogonalised(
    edges: Sequence[Edge],
    nodes: Sequence[Node],
    keep_legal: AbstractSet[str] = frozenset(),
    step: int = STAIR_STEP,
) -> list[Edge]:
    """Return ``edges`` with every route rewritten to axis-aligned legs (v1.6.0).

    An ``orthogonalEdgeStyle`` edge never draws a diagonal: when two consecutive
    points are not axis-aligned, draw.io inserts its own corner and **picks the
    direction**. So an unaligned waypoint is not a diagonal on screen — it is a
    corner the author did not specify, which is how an edge ends up grazing a glyph
    or sliding along a border even though every waypoint looked deliberate.

    Applying :func:`rule_engine.geometry.orthogonalise_route` here, in the shared
    builder, covers **both** authoring paths from one place: the lane-grid layout
    engine already aligns the routes it computes, and this catches the diagrams
    whose waypoints are hand-written coordinate literals (the five per-provider
    reference examples). It also makes the alignment a property of the *builder*,
    so a new generator inherits it without knowing the rule exists.

    A route that is already orthogonal with perpendicular contact legs is returned
    unchanged, so this is a no-op for a correct hand-authored edge.
    ``keep_legal`` (1.13.0 phase 3): ids of pinned edges whose route, when it is
    already legal (:func:`rule_engine.geometry.pin_is_legal`), is returned
    verbatim, so the contact-approach stretch does not move a deliberate lane
    (a 20px approach stays 20px instead of becoming ``STAIR_STEP``).

    **Contacts are grid-resolved first.** A hand-written fraction such as ``0.25``
    on a 78px icon resolves to ``y0 + 19.5`` — half a pixel off the 10-grid that
    every waypoint snaps to. Aligning a snapped waypoint to that contact would
    leave a permanent 0.5px kink, which is the skew that made arrowheads look bent.
    Nudging the *fraction* so the absolute contact lands on the grid removes it, and
    converges the hand-authored values onto the same ones the layout engine's
    ``_grid_contact`` produces (``0.25 → 0.2564``, ``0.5 → 0.5128``), so the two
    authoring paths agree. The nudge is under half a grid step, so the contact stays
    on the same face and the directional contract is unaffected.
    """
    from rule_engine.geometry import (
        Box,
        contact_faces,
        grid_resolve_contact,
        orthogonalise_route,
        pin_is_legal,
    )

    boxes = {n.id: Box(n.id, n.x, n.y, ICON_SIZE, ICON_SIZE) for n in nodes}
    out: list[Edge] = []
    for e in edges:
        src, tgt = boxes.get(e.source), boxes.get(e.target)
        if src is None or tgt is None:
            out.append(e)
            continue
        exit_abs, exit_frac = grid_resolve_contact(src, e.exit)
        entry_abs, entry_frac = grid_resolve_contact(tgt, e.entry)
        legal = e.id in keep_legal and pin_is_legal(
            exit_abs, e.points, entry_abs, exit_frac, entry_frac, src, tgt
        )
        pts = orthogonalise_route(
            exit_abs,
            e.points,
            entry_abs,
            contact_faces(*exit_frac),
            contact_faces(*entry_frac),
            stretch=not legal,
            step=step,
        )
        out.append(replace(e, exit=exit_frac, entry=entry_frac, points=tuple(pts)))
    return out


def _pin_pull_lines(
    before: Sequence[Edge], after: Sequence[Edge], pinned: AbstractSet[str]
) -> list[str]:
    """One ``pin-pulled:<id>:<n>`` line per pinned edge whose waypoints
    :func:`_orthogonalised` moved (FB-27): the approach lane of an illegal or
    unkept pin is pulled to the minimum approach (``STAIR_STEP``, 30px, from the
    icon face, i.e. ``icon_top - 30`` for a top entry) and the waypoints are
    aligned. ``n`` is the number of waypoints that changed."""
    out: list[str] = []
    for b, a in zip(before, after, strict=True):
        if b.id not in pinned or not b.points or tuple(b.points) == tuple(a.points):
            continue
        moved = sum(p != q for p, q in zip(b.points, a.points, strict=False))
        moved += abs(len(a.points) - len(b.points))
        out.append(f"pin-pulled:{b.id}:{moved}")
    return sorted(out)


def _marker_value(marker: str, skin: Skin | None) -> str:
    """The edge-label value for a numbered marker.

    ``marker_badge='none'`` (default) → the bare escaped number, byte-identical
    to 1.10.12. ``circle``/``square`` wrap the number in an HTML label that
    draws a filled badge with a white numeral BESIDE the line (an edge label is
    offset from the stroke, not painted on it). Crucially the badge keeps the
    number as the edge's LABEL: the parser strips HTML (`drawio_model` label
    decoding), so ``label.strip().isdigit()`` still holds and every marker check
    (``marker-label-collision``, ``marker-collision``, the hygiene pass) sees the
    marker at the same ``label_pos`` anchor — no geometry is re-pointed, and the
    badge is a pure presentation wrapper around the existing marker label."""
    # An empty / blank marker has no number to show, so it must render as
    # NOTHING — never a badge disc. G23 (1.11.0): the two legs of a materialized
    # vpc_peering node (and any peering leg) carry an empty marker; with a
    # geometry-bearing badge skin (``circle``/``square``) a blank marker would
    # otherwise draw a meaningless empty dark disc on each leg before/after the
    # VPC Peering icon. Returning "" here suppresses the badge for every
    # empty-marker edge, so a peering leg is a clean line into the icon.
    if marker is None or str(marker).strip() == "":
        return ""
    esc = _xml_escape(marker)
    if skin is None or skin.marker_badge in ("none", "", None):
        return esc
    # 1.13.0: a WORD label (a materialized peering leg's ``peering``) is a
    # plain edge label, never a numbered badge.
    if not re.fullmatch(r"[\d\s,/&+-]+", str(marker)):
        return esc
    radius = "50%" if skin.marker_badge == "circle" else "3px"
    # Inline-styled span: filled dark disc/box, white bold numeral. Single
    # quotes inside so the double-quoted XML attribute stays well-formed; the
    # whole value is XML-escaped (& < >) by wrapping the pre-built markup.
    span = (
        "&lt;span style='display:inline-block;min-width:16px;height:16px;"
        "line-height:16px;padding:0 2px;border-radius:" + radius + ";"
        "background:#1A1A1A;color:#FFFFFF;font-weight:bold;text-align:center;"
        "font-size:11px'&gt;" + esc + "&lt;/span&gt;"
    )
    return span


def _geom_x(label_pos: float) -> str:
    """The signed ``mxGeometry x`` for a ``0..1`` ``label_pos`` (4 decimals, as
    :func:`rule_engine.orthogonalise._set_geom_relative_x` writes it).

    shortcut: the geometry parser reads ``x=0`` as "no x" (an unpinned marker),
    so the exact middle is written as ``0.0001`` (0.005% of the route off the
    midpoint) to stay pinned; upgrade when the parser keeps presence."""
    text = f"{2.0 * label_pos - 1.0:.4f}".rstrip("0").rstrip(".")
    return "0.0001" if text in ("0", "-0") else text


def _edge_font_px(e: Edge, skin: Skin | None) -> float:
    """12 unless the skin carries a slide font: a numeric marker uses
    ``marker_px``, any other edge label ``edge_text_px``."""
    if skin is None:
        return 12
    is_marker = bool(re.fullmatch(r"[\d\s,/&+-]*", str(e.marker or "")))
    px = skin.marker_px if is_marker else skin.edge_text_px
    return 12 if px is None else px


def edge_cell(
    e: Edge, parent: str = "1", origin: tuple[float, float] = (0, 0), skin: Skin | None = None
) -> str:
    """Emit one edge cell. ``parent`` / ``origin``: the cell the edge is a child
    of and that cell's absolute origin — draw.io stores an edge's waypoints
    relative to its parent, so they are written as ``point - origin``.

    ``skin``: when it carries ``edge_stroke`` a ``strokeColor=<hex>`` token is
    appended; ``None`` / an unset ``edge_stroke`` emits NO colour token — the
    exact 1.10.12 byte output (draw.io default black)."""
    dash = "dashed=1;" if (e.dashed or e.peering or e.unconfirmed or e.control) else ""
    # 1.13.0 phase 3 item 18: an unconfirmed edge carries the machine-readable
    # overlay token the linter reads (overlay-legend-coverage) plus a long-gap
    # dash pattern distinct from a plain dashed edge; appended LAST so it never
    # reorders the existing tokens (a non-unconfirmed edge is byte-identical).
    unconfirmed_tok = "dashPattern=8 8;overlay=unconfirmed;" if e.unconfirmed else ""
    # 1.22.0: opt-in mode / control tokens, appended with the unconfirmed token
    # (empty by default, so an unmoded edge is byte-identical).
    if e.control:
        unconfirmed_tok += "dashPattern=1 3;edgekind=control;"
    if e.mode:
        unconfirmed_tok += f"edgemode={e.mode};"
    if e.trunk:
        unconfirmed_tok += f"trunk={e.trunk};"
    ex, ey = e.exit
    nx, ny = e.entry
    if e.peering:
        # Theme 16: a peering link is symmetric and undirected — a dashed line
        # with NO head on either end. startArrow=none + endArrow=none passes
        # arrow-style (none is accepted) and edge-bidirectional (either-none →
        # not double-headed). Keeps the orthogonal routing + contact contract.
        heads = "startArrow=none;startFill=0;endArrow=none;endFill=0;"
    else:
        # Open arrowhead (endArrow=open;endFill=0) and a >= 1pt stroke, per AWS
        # diagram conventions (diagram-standards "Accessibility & Contrast" /
        # arrow-style lint rule): open pointers read cleaner than heavy filled
        # heads and the stroke stays visible when scaled down.
        heads = "endArrow=open;endFill=0;"
    # Style channel: an explicit edge colour from the skin. Appended LAST so it
    # never reorders the existing tokens; absent → no token (byte-identical).
    stroke = ""
    if skin is not None and skin.edge_stroke:
        stroke = f"strokeColor={skin.edge_stroke};"
    style = (
        f"edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;{heads}"
        f"strokeWidth={EDGE_STROKE_WIDTH};{dash}{unconfirmed_tok}{stroke}"
        f"exitX={ex};exitY={ey};exitDx=0;exitDy=0;exitPerimeter=0;"
        f"entryX={nx};entryY={ny};entryDx=0;entryDy=0;"
        f"fontSize={_edge_font_px(e, skin):g};fontStyle=1"
    )
    # G23 (1.11.0): a peering edge keeps its symmetric dashed no-arrow STYLE but
    # prints NO on-canvas word. Theme 16 drew the marker text ("peering") on the
    # line; that is out of standard — a peering is documented in the Flow
    # narrative (or, on a network topology view, materialized as a vpc_peering
    # resource node, see layout.peering). So emit an empty value when
    # peering=True; every non-peering edge keeps its numbered marker verbatim.
    # 1.13.0 (item 5e): a hand-pinned build that WANTS a labelled peering leg
    # uses :func:`peering_legs`, which emits plain (``peering=False``) legs that
    # carry the ``peering`` word — so the label fix lives there, not here, and
    # G23's empty-value rule for a direct ``peering=True`` edge is unchanged.
    value = "" if e.peering else _marker_value(e.marker, skin)
    head = (
        f'        <mxCell id="{e.id}" value="{value}" style="{_style_attr(style)}" '
        f'edge="1" parent="{parent}" source="{e.source}" target="{e.target}">\n'
    )
    # FB-24: an explicit marker position is the signed x of the label geometry.
    xattr = "" if e.label_pos is None else f' x="{_geom_x(e.label_pos)}"'
    if e.points:
        ox, oy = origin
        pts = "".join(
            f'              <mxPoint x="{px - ox:.2f}" y="{py - oy:.2f}" />\n'
            for px, py in e.points
        )
        return (
            head
            + f'          <mxGeometry{xattr} relative="1" as="geometry">\n'
            + '            <Array as="points">\n'
            + pts
            + "            </Array>\n"
            + "          </mxGeometry>\n"
            + "        </mxCell>\n"
        )
    return head + f'          <mxGeometry{xattr} relative="1" as="geometry" />\n        </mxCell>\n'


def text_cell(
    cid: str,
    lines: Sequence[str],
    x: int,
    y: int,
    w: int = 320,
    h: int = 200,
    skin: Skin | None = None,
) -> str:
    value = "&#10;".join(_xml_escape(line) for line in lines)
    style = _TEXT_STYLE
    skin = DEFAULT_SKIN if skin is None else skin
    if skin.font_px != MIN_FONT_SIZE:
        style = style.replace(f"fontSize={MIN_FONT_SIZE};", f"fontSize={skin.font_px:g};", 1)
    # Style channel: swap the furniture border colour. No skin means DEFAULT_SKIN
    # (soft); the base style is the classic look, so ``Skin.preset("classic")``
    # leaves it untouched (byte-identical to the pre-soft output). Only a
    # non-black furniture_stroke rewrites the single strokeColor token in place,
    # preserving token order (fillColor and spacing are untouched).
    if skin.furniture_stroke != "black":
        style = style.replace("strokeColor=#000000", f"strokeColor={skin.furniture_stroke_hex()}")
    if skin.furniture_fill != "#FFFFFF":
        style = style.replace("fillColor=#FFFFFF", f"fillColor={skin.furniture_fill}", 1)
    if skin.furniture_font_color is not None:
        style = style.replace("fillColor=", f"fontColor={skin.furniture_font_color};fillColor=", 1)
    return (
        f'        <mxCell id="{cid}" value="{value}" style="{_style_attr(style)}" '
        f'vertex="1" parent="1">\n'
        f'          <mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry" />\n'
        "        </mxCell>\n"
    )


#: The full standard Legend. 1.13.0: no longer in ``__all__`` (a builder should
#: call :func:`legend_lines_for` so only drawn boundaries are named); the name
#: stays importable for existing builders.
STANDARD_LEGEND_LINES = (
    "Legend",
    "Solid line = primary flow",
    "Dashed line = asynchronous / event-driven flow",
    "Red = blocked / missing / disabled",
    "🆕 = new in version N",
    "🔄 = changed in version N",
    # 1.10.3: boundaries are named by NESTING and caption, not by line style —
    # AWS Account / VPC are solid vendor groups, Azure's VNet is dotted, OCI's
    # Region is filled. "Dashed" was wrong on every provider but generic.
    "Outer boundary = stack Boundary (captioned; provider style)",
    "Inner boundary = Network Boundary (captioned; provider style)",
    "Numbered markers (1..N) = ordered data flow steps; see Flow list",
)

#: The standard Legend marker line (box / panel modes) and its
#: ``flow_steps='document'`` replacement, which points at the companion's
#: ``## Flow`` section instead of an on-canvas Flow list (1.13.0).
_BOX_MARKER_LEGEND_LINE = "Numbered markers (1..N) = ordered data flow steps; see Flow list"
DOCUMENT_MARKER_LEGEND_LINE = (
    "Numbered markers (1..N) = ordered data flow steps; see companion Flow section"
)
_FLOW_STEP_LINE_RE = re.compile(r"^\s*(\d+)\s*[.)]")


def _flow_body(flow_lines: Sequence[str]) -> list[str]:
    """``flow_lines`` without its leading ``Flow`` header (when present)."""
    lines = [str(line) for line in flow_lines]
    if lines and lines[0].strip().casefold() == "flow":
        lines = lines[1:]
    return lines


def _starts_with_flow_header(flow_lines: Sequence[str]) -> bool:
    """True when the first non-empty line of ``flow_lines`` is the ``Flow`` header."""
    first = next((str(line) for line in flow_lines if str(line).strip()), "")
    return first.strip().casefold() == "flow"


def _with_flow_header(flow_lines: Sequence[str], flow_steps: str) -> Sequence[str]:
    """``flow_lines`` with the ``Flow`` header box / panel mode needs (FB-HM-2).

    Box and panel mode wrote ``flow_lines`` verbatim, so a caller that omitted the
    ``Flow`` header got a cell the linter could not identify (its steps were then
    read from the companion, or reported ``flow-steps-missing``). Document mode
    adds the header itself (:func:`document_flow_index`)."""
    if flow_steps == "document" or not flow_lines:
        return flow_lines
    if not _starts_with_flow_header(flow_lines):
        flow_lines = ("Flow", *flow_lines)
    return _blank_before_headers(flow_lines)


def _blank_before_headers(flow_lines: Sequence[str]) -> Sequence[str]:
    """Insert a blank line before each section header line (FB-HM-9).

    A header is a non-empty line after the leading ``Flow`` that is not a
    numbered step. The box is plain text (real bold would need HTML values,
    which the linter's first-line ``Flow`` match cannot read), so a gap is the
    visual separator. The linter drops blank Flow lines when parsing."""
    out: list[str] = []
    seen_flow = False
    for line in flow_lines:
        text = str(line)
        if not seen_flow:
            seen_flow = bool(text.strip())
            out.append(line)
            continue
        is_header = bool(text.strip()) and not _FLOW_STEP_LINE_RE.match(text)
        if is_header and out and out[-1].strip():
            out.append("")
        out.append(line)
    return out


def document_flow_index(flow_lines: Sequence[str], diagram_name: str) -> tuple[str, ...]:
    """The on-canvas Flow INDEX a ``flow_steps='document'`` diagram draws (1.13.0).

    ``Flow``, then any section header lines the Flow list carries (Theme 28,
    e.g. ``Ingest (1-4)``), then one pointer line naming the companion section
    that holds the steps: ``Steps 1–N: see companion <name>.diagram.md → ## Flow``
    (N = the highest step number). The linter recognises the ``see companion``
    pointer and reads the steps from the companion."""
    body = _flow_body(flow_lines)
    nums = [int(m.group(1)) for line in body if (m := _FLOW_STEP_LINE_RE.match(line))]
    headers = [line.strip() for line in body if line.strip() and not _FLOW_STEP_LINE_RE.match(line)]
    rng = f"Steps 1–{max(nums)}" if nums else "Steps"
    return ("Flow", *headers, f"{rng}: see companion {diagram_name}.diagram.md → ## Flow")


def flow_companion_section(flow_lines: Sequence[str]) -> str:
    """The companion ``## Flow`` section for ``flow_lines`` (1.13.0).

    A builder using ``flow_steps='document'`` writes this into its
    ``.diagram.md``; the linter reads the numbered ``N.`` lines of that section
    (until the next heading) as the diagram's Flow legend. Section header lines
    (Theme 28) become bold paragraphs, so they never end the section."""
    out: list[str] = ["## Flow", ""]
    for line in _flow_body(flow_lines):
        text = line.strip()
        if not text:
            continue
        if _FLOW_STEP_LINE_RE.match(text):
            out.append(text)
        else:
            if out[-1] != "":
                out.append("")
            out += [f"**{text}**", ""]
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


#: The Legend lines that name a boundary, and the boundary kind each requires.
_OUTER_BOUNDARY_LINE = "Outer boundary = stack Boundary (captioned; provider style)"
_INNER_BOUNDARY_LINE = "Inner boundary = Network Boundary (captioned; provider style)"


def legend_lines_for(boundaries: Sequence[Boundary]) -> tuple[str, ...]:
    """Return the standard Legend lines for the boundaries actually drawn (1.10.7).

    The outer/inner boundary lines are required only when that boundary is on the
    canvas (diagram-standards → Mandatory Legend Block): ``Outer boundary = …``
    needs an ``account`` box and ``Inner boundary = …`` a ``vpc`` box. When no
    boundary declares a ``kind`` (a hand-authored builder that never set one) the
    legend is :data:`STANDARD_LEGEND_LINES` unchanged; with no boundaries at all,
    or with kinds declared, a line whose boundary is absent is dropped.
    """
    kinds = {b.kind for b in boundaries}
    if boundaries and kinds == {""}:
        return STANDARD_LEGEND_LINES
    drop = set()
    if "account" not in kinds:
        drop.add(_OUTER_BOUNDARY_LINE)
    if "vpc" not in kinds:
        drop.add(_INNER_BOUNDARY_LINE)
    return tuple(line for line in STANDARD_LEGEND_LINES if line not in drop)


def _drop_undrawn_boundary_lines(
    lines: Sequence[str],
    boundaries: Sequence[Boundary],
) -> tuple[str, ...]:
    """Drop an explicit Legend's boundary lines that describe no drawn box (1.13.0).

    ``build_diagram`` used to pass a caller's ``legend_lines`` through verbatim,
    so a builder that started from :data:`STANDARD_LEGEND_LINES` on an
    account-only canvas (SEP 01 / 04) still listed ``Inner boundary = ...`` and
    tripped ``legend-boundary-coverage``. When the boundaries declare a
    ``kind`` (the builder states what it draws), the standard ``Inner
    boundary`` line is dropped unless a boundary sits strictly inside another
    (the structural test the lint rule uses,
    :func:`rule_engine.geometry._container_nesting`). Only that line is ever
    filtered: ``Outer boundary`` is kept (any declared boundary satisfies it),
    as is every other line and a legend whose boundaries declare no kind, so
    the filter only removes a line lint would flag. A dropped line is logged
    as a WARNING on ``rule_engine.diagram_layout``, so the caller sees that
    its explicit Legend was edited.
    """
    lines = tuple(lines)
    if not boundaries or {b.kind for b in boundaries} == {""}:
        return lines
    has_inner = any(
        o.x <= i.x
        and i.x + i.w <= o.x + o.w
        and o.y <= i.y
        and i.y + i.h <= o.y + o.h
        and o.w * o.h > i.w * i.h
        for i in boundaries
        for o in boundaries
        if i is not o
    )
    if has_inner or _INNER_BOUNDARY_LINE not in lines:
        return lines
    logging.getLogger("rule_engine.diagram_layout").warning(
        "build_diagram dropped a Legend line that names no drawn boundary: %r "
        "(no boundary is nested inside another)",
        _INNER_BOUNDARY_LINE,
    )
    return tuple(line for line in lines if line != _INNER_BOUNDARY_LINE)


def _node_membership(
    nodes: Sequence[Node],
    boundaries: Sequence[Boundary],
    membership: Mapping[str, str] | None = None,
) -> dict[str, tuple[str, int, int]]:
    """Map node id -> (host boundary id, host x, host y) for structural nesting.

    Wave C (container-cell model): a node is a *structural member* of the
    tightest Boundary that geometrically contains its icon box. Emitting it as a
    child of that boundary (``parent=<id>`` + geometry relative to the host
    origin) makes membership checkable (Theme 27) while — per the proven spike —
    keeping every absolute position, hence every lint verdict and the raster,
    identical. A node contained by NO boundary (an external actor to the left /
    above) keeps ``parent="1"`` and is absent from the map.

    Containment is the icon box (not the caption): a boundary wraps its members'
    icons, and the label band hangs below. Ties (equal area) are impossible for
    well-formed nested boundaries; the smallest-area winner is deterministic.
    """
    host: dict[str, tuple[str, int, int]] = {}
    by_id = {b.id: b for b in boundaries}
    for n in nodes:
        if membership is not None and n.id in membership:
            # 1.13.0 (task item 13): the caller's spec membership is used
            # verbatim — ``""`` is the root layer; an id names the host box.
            # A node the mapping omits (or whose box is not drawn) falls back
            # to geometry.
            bid = membership[n.id]
            if not bid:
                continue
            hb = by_id.get(bid)
            if hb is not None:
                host[n.id] = (hb.id, hb.x, hb.y)
                continue
        best_id, best_x, best_y, best_area = None, 0, 0, None
        for b in boundaries:
            if (
                b.x <= n.x
                and b.y <= n.y
                and n.x + ICON_SIZE <= b.x + b.w
                and n.y + ICON_SIZE <= b.y + b.h
            ):
                area = b.w * b.h
                if best_area is None or area < best_area:
                    best_id, best_x, best_y, best_area = b.id, b.x, b.y, area
        if best_id is not None:
            host[n.id] = (best_id, best_x, best_y)
    return host


#: Theme 43 — body aspect at/above which the Flow/Legend move BELOW the body as
#: a right-aligned horizontal row (Mode B) instead of a right-margin top stack
#: (Mode A). Calibrated on the SEP + shipped corpus: every shipped golden body is
#: <= 2.02, SEP 02/06/07 are >= 2.50, so 2.2 is a clean separating threshold and
#: no golden crosses it (an engine-level rule stays byte-inert on the corpus).
ASPECT_LEGEND_BELOW = 2.2


def theme43_legend_placement(
    nodes: Sequence[Node],
    boundaries: Sequence[Boundary],
    flow_lines: Sequence[str],
    legend_lines: Sequence[str],
    legend_w: int,
    *,
    pad: int = CONTAINER_PAD,
    engine_legend_x: int | None = None,
    edges: Sequence[Edge] = (),
):
    """Aspect-driven Flow/Legend placement (Theme 43).

    Returns ``(legend_x, legend_y_flow, legend_mode, page_w, page_h)``.

    The subject body is every node icon + boundary box (NOT the legend). When the
    body is squarish or tall (``aspect < ASPECT_LEGEND_BELOW``) use **Mode A**: the
    two boxes stack in the right margin, their shared left edge one pad past the
    body's right edge, TOP-aligned to the body top. When the body is physically
    wide-and-short (``aspect >= ASPECT_LEGEND_BELOW``) use **Mode B**: the two
    boxes sit side-by-side BELOW the body — kept below (not right of) the body so
    the legend never drives the canvas width (the flow 1600px raster budget holds).

    Mode B, 1.10.12 WS6 (C9): the row is LEFT-aligned with the body and starts
    one pad below the body's lowest node caption, container or edge waypoint
    (``edges``, optional). Before, it was right-aligned and a full row step
    below the bare icons, which left the lower-left quadrant of SEP 02/06/07
    empty (the largest empty rectangle of the canvas). ``legend-placement``
    accepts a box that sits below the whole body."""
    from rule_engine.geometry import caption_band

    rights = [b.x + b.w for b in boundaries] + [n.x + ICON_SIZE for n in nodes]
    lefts = [b.x for b in boundaries] + [n.x for n in nodes]
    tops = [b.y for b in boundaries] + [n.y for n in nodes]
    bottoms = [b.y + b.h for b in boundaries] + [n.y + ICON_SIZE for n in nodes]
    # Mode B clears the real body bottom: node captions and edge waypoints too.
    low: list[float] = list(bottoms)
    node_font = font_px_of(_LABEL_STYLE)
    low += [n.y + ICON_SIZE + caption_band(n.label, font_px=node_font) for n in nodes]
    low += [p[1] for e in edges for p in (e.points or ())]
    body_left = min(lefts, default=0)
    body_right = max(rights, default=0)
    body_top = min(tops, default=0)
    body_bottom = max(bottoms, default=0)
    body_w = body_right - body_left
    body_h = body_bottom - body_top
    aspect = (body_w / body_h) if body_h else 1.0

    # Box heights: a line-count estimate (the renderer uses ~16px/line plus the
    # box's own top/bottom padding). This only sizes the page and the stack gap;
    # the exact wrapped height is build_diagram's own `_text_h`, which lays the
    # cells. A small over-estimate is harmless (slightly taller page).
    _LINE = 16
    flow_h = len(tuple(flow_lines)) * _LINE + 2 * pad
    legend_h = len(tuple(legend_lines)) * _LINE + 2 * pad

    if aspect >= ASPECT_LEGEND_BELOW:
        # Mode B — side-by-side row below the body, left edge = body left.
        row_w = 2 * legend_w + GRID
        legend_x = int(body_left)
        legend_y_flow = int(-(-(max(low, default=body_bottom) + pad) // GRID) * GRID)
        legend_mode = "row-below"
        row_bottom = legend_y_flow + max(flow_h, legend_h)
        page_w = int(max(body_right, legend_x + row_w)) + 2 * pad
        page_h = int(row_bottom) + 2 * pad
    else:
        # Mode A — right-margin vertical stack, top-aligned to the body top.
        # Use the engine's caption-safe right-margin x (``place_legend_for`` already
        # clears node captions that overhang the icon right edge) as the floor, so
        # the stack never lands on a caption or an edge that reaches a right-side
        # node — falling back to body_right+pad only when no engine value is given.
        legend_x = int(max(body_right + pad, engine_legend_x or 0))
        legend_y_flow = int(body_top)
        legend_mode = "stack"
        stack_bottom = legend_y_flow + flow_h + GRID + legend_h
        page_w = int(legend_x + legend_w) + 2 * pad
        page_h = int(max(body_bottom, stack_bottom)) + 2 * pad
    return legend_x, legend_y_flow, legend_mode, page_w, page_h


@fresh_scoped
def build_diagram(
    *,
    diagram_id: str,
    diagram_name: str,
    title: str,
    boundaries: Sequence[Boundary],
    nodes: Sequence[Node],
    edges: Sequence[Edge],
    flow_lines: Sequence[str],
    legend_x: int,
    legend_y_flow: int = 120,
    legend_y_legend: int = 360,
    legend_w: int | None = None,
    legend_lines: Sequence[str] | None = None,
    legend_mode: str = "stack",
    page_w: int = 1850,
    page_h: int = 950,
    caption_safe: bool = True,
    caption_plan=None,
    skin: Skin | None = None,
    flow_groups: Sequence[tuple[str, Sequence[str]]] = (),
    flow_steps: str = "box",
    flow_columns: int | None = None,
    band_groups: Sequence[tuple[str, Sequence[str]]] = (),
    band_group_styles: dict | None = None,
    container_caption_wrap: int = 0,
    node_caption_wrap: int = 0,
    callouts: Sequence[Callout] = (),
    membership: Mapping[str, str] | None = None,
    respect_pins: bool | None = None,
    reroute_report: list[str] | None = None,
    pinned_ids: Iterable[str] | None = None,
    growth_report: list[str] | None = None,
    max_container_growth: int | None = None,
    corner_exits: bool = False,
    caption_aware: bool = False,
    overlay_labels: Mapping[str, str] | None = None,
    emphasis_labels: Mapping[str, str] | None = None,
    marker_report: list[str] | None = None,
    title_mode: str = "visible",
    flow_xy: tuple[int, int] | None = None,
    legend_xy: tuple[int, int] | None = None,
    approach_step: int | None = None,
) -> str:
    """Assemble a full ``.drawio`` document from the standard building blocks.

    Every route is orthogonalised (:func:`_orthogonalised`). Then, with
    ``caption_safe`` (the default), every edge whose route strikes its OWN
    source or target caption is re-routed via the side corridor (Variant A,
    :func:`rule_engine.caption_routing.plan_caption_safe_routes`, 1.10.12 WS2),
    judged on the finished document so the caption widths and obstacles are the
    linter's; a re-route is kept only when it adds no crossing and no routing
    finding. A container whose right-edge node needs a side corridor grows
    right/down to hold it (with its ancestors and the right-margin Flow/Legend). The layout engine's oracle serializes candidates with
    ``caption_safe=False`` so it keeps judging the geometry it routed.

    ``caption_plan`` (from :func:`caption_safe_plan`) applies a precomputed
    plan instead of planning on this document.

    Edges are drawn beneath the vertices (:func:`_edge_slots`), so a node's
    caption background masks any line that still passes under its name.

    Numbered flow markers are de-collided from each other and slid along their
    own edge off any foreign edge's line (``orthogonalise.marker_hygiene_text``,
    1.10.7). The pass is idempotent and leaves the document byte-identical when
    no marker collides.

    ``flow_columns`` (FEAT-001 B, backlog item G22) reflows a long numbered
    ``Flow`` list into ``N`` balanced side-by-side columns on canvas instead of
    one tall box. ``None`` (the default) keeps the single Flow box and is
    **byte-identical** to prior output; ``N`` (``>= 1``) splits the marker lines
    (every line after the ``Flow`` header) across ``N`` columns, each a separate
    text cell sized to its own longest line, preserving **every** marker line so
    ``flow-legend`` coverage still holds. The column block keeps the Flow+Legend
    pair sharing one aligned right-margin silhouette (or the row-below mode).

    ``membership`` (1.13.0): ``{node_id: boundary_id}`` (``""`` = root layer),
    e.g. :func:`rule_engine.layout.membership_of`. When given, a listed node is
    parented to the box the spec puts it in, never to a box it merely
    overlaps; ``None`` (default) keeps the geometric tightest-box rule.

    ``respect_pins`` (1.13.0): an input edge with explicit ``points`` is
    *pinned*. A pin that is already legal (axis-aligned, contact legs head-on,
    exit right/bottom, entry left/top, no self-pierce;
    :func:`rule_engine.geometry.pin_is_legal`) keeps its approach lane verbatim
    whenever it is *kept*: the lane is NOT stretched to the minimum approach
    (:data:`STAIR_STEP`, three grid steps, which an unpinned or illegal route
    is given). An illegal pin is always repaired.

    - ``True`` — the finishing passes never move a pinned edge (it stays an
      obstacle) and every legal pin is kept.
    - ``None`` (the default) — legal pins are kept whether they are inferred
      from ``Edge.points`` (``pinned_ids is None``) or named explicitly
      (``pinned_ids=("e1", …)``); naming a hand pin must never give it LESS
      protection than leaving it inferred. The finishing passes may still
      re-route a pin (logged as a warning on the ``rule_engine.diagram_layout``
      logger and appended to ``reroute_report`` when a list is given), and
      (phase 3) each such re-route is kept only when the pin itself would score
      worse (per-edge no-worse guard, at most ``_PIN_GUARD_MAX`` edges). The
      exception is ``pinned_ids=()`` (engine/solver seeds, below): those are
      stretched to :data:`STAIR_STEP` like an unpinned route, because an Edge
      cannot tell a hand pin from a ``layout()`` route copied into ``points``
      and freezing the engine's own routes regressed every seed-carrying
      builder (measured 1.13.0 phase 3: SEP 08 collinear pairs 1 -> 6, the
      coordinate-free 03 0 -> 2).
    - ``False`` — every pin is stretched to :data:`STAIR_STEP` and the
      finishing passes may move it freely (re-routes logged / reported as
      above).

    The minimum approach an unpinned or illegal (or ``pinned_ids=()`` seed)
    route gets is :data:`STAIR_STEP` (three grid steps) before the entry face
    and after the exit face.
    ``growth_report`` (1.19.0, opt-in): when a list is given, one line per
    container the finishing passes grew is appended:
    ``container-grown:<id>:+<dw>x+<dh>:edge=<ids>`` (edges whose re-route
    reaches the old border; ``-`` when none), and
    ``container-growth-not-applied:<id>`` for a nested container the plan
    sized but only top-level boxes are resized (shortcut: nested growth is
    reported, not applied). ``max_container_growth`` (px, per side): ``None``
    keeps the planner default (60); ``0`` is a fixed grid, so the planner
    only takes routes that fit inside the containers. A caller-supplied
    ``caption_plan`` growing past the bound adds ``growth-over-limit:<id>``.
    Neither parameter changes the output when left at its default.
    ``corner_exits`` (1.23.0, FB-HM-6, opt-in): on a source whose right face is
    full, so a branch must leave the bottom through the node's own caption, let
    the caption-safe pass move that exit to a bottom corner outside the caption
    text, wrapping a hyphenated caption onto two lines when that frees one
    (``caption_routing._CORNER_EXIT_FALLBACK``, off by default since 1.11.0).
    Pair it with ``DiagramSpec.face_capacity`` 4 or 5. ``False`` (default) is
    byte-identical.
    ``caption_aware`` (1.24.0, opt-in): before routing, move every unpinned
    bottom-centre exit whose source caption sits below the icon to the source's
    right face when that face has fewer than two exits, routed as a right step
    past the caption then a drop into the target's top
    (:func:`_caption_aware_edges`). The document is built both ways and linted;
    the aware one is kept only when it has fewer own-caption cuts, is no worse on
    the finishing score (``rule_violations`` errors, crossings,
    ``container-overlap``) and passes the rollback guard
    (:func:`_aware_is_better`: no new blocking rule, no WARNING rule the plain
    build lacks, no higher count on :data:`_AWARE_COUNT_RULES`); otherwise the
    plain build is returned. No ``edge-direction`` exemption is added. ``False``
    (default) is byte-identical.
    ``marker_report`` (1.19.0, opt-in): when a list is given, one line
    ``marker-moved:<edge>:<requested>-><final>`` (both ``0..1``) is appended for
    each edge whose explicit ``Edge.label_pos`` the marker de-collision pass had
    to slide off a caption, icon, border or another line. It never changes the
    output.
    ``overlay_labels`` (1.19.0, opt-in): ``{overlay term: display label}``;
    each node carrying the term gets ``overlaylabel=<label>`` in its style
    (``overlay=<term>`` stays the key), and the caller's Legend may name the
    label instead of the token (:func:`overlay_legend_lines` builds such a
    line). Invalid labels raise ``ValueError`` (:func:`check_overlay_label`).
    ``emphasis_labels`` (1.20.0, opt-in): ``{emphasis term: display label}`` for
    the nodes and boundaries carrying ``emphasis`` (``muted`` / ``highlight``,
    FB-23); same validation and ``emphasislabel=`` token as ``overlay_labels``.
    An unknown ``emphasis`` raises ``ValueError``. :func:`emphasis_legend_lines`
    builds the matching Legend lines.
    Slide-class options (1.20.0, all opt-in; the defaults are byte-identical):
    ``title_mode="metadata"`` writes the title cell with ``visible="0"``, so
    the title stays in the file (``title-versioned`` still checks it) but is
    neither drawn nor counted in the canvas; ``flow_xy`` / ``legend_xy`` pin the
    Flow box and the Legend box to their own ``(x, y)`` independently of
    ``legend_x`` (FB-19); ``approach_step`` replaces :data:`STAIR_STEP` as the
    minimum contact approach of the builder's route normalisation only (FB-10;
    the layout engine's routers and the later repair passes keep 30 px).
    ``pinned_ids`` (1.13.0): which edges count as pinned. ``None`` (default)
    means every edge with explicit ``points``. A builder that hands over
    ``layout()``-routed edges (their points are the engine's own route, not a
    hand pin) passes ``()``, so no false reroute warning is logged; with
    ``respect_pins=True`` only the listed edges are frozen. Edges that carry
    ``points`` but are not listed are engine/solver seeds: they are re-routed
    freely and only mentioned at DEBUG, never as "hand-pinned".
    """
    if title_mode not in ("visible", "metadata"):
        raise ValueError(f"unknown title_mode {title_mode!r}; must be 'visible' or 'metadata'")
    if caption_aware:
        return _build_caption_aware(dict(locals()))
    if approach_step is not None and approach_step < GRID:
        raise ValueError(f"approach_step must be >= {GRID} (one grid step); got {approach_step!r}")
    # 1.11.0 WS2: fail-honest on an unknown flow_steps presentation mode.
    if flow_steps not in ("box", "document", "panel"):
        raise ValueError(
            f"unknown flow_steps {flow_steps!r}; must be one of "
            "'box' (default), 'document', 'panel'"
        )
    # FEAT-001 (B) / backlog G22: fail-honest on an invalid flow_columns count.
    if flow_columns is not None and flow_columns < 1:
        raise ValueError(
            f"flow_columns must be >= 1 (or None for a single box); got {flow_columns!r}"
        )
    # 1.13.0: the ``standby`` label channel (``-standby`` suffix) is applied
    # before anything measures a caption.
    nodes = _overlay_labelled(nodes)
    if overlay_labels or any(n.overlay_label for n in nodes):
        nodes = _with_overlay_labels(nodes, overlay_labels)
    # 1.14.0 (RE-FB-002): role tokens + badges for look-alike glyphs.
    if emphasis_labels or any(n.emphasis for n in nodes) or any(b.emphasis for b in boundaries):
        nodes = _with_emphasis_labels(nodes, emphasis_labels)
        boundaries = _with_emphasis_labels(boundaries, emphasis_labels)
    nodes = _resolve_role_badges(nodes, title)
    # 1.13.0 phase 3 (item 7b): wrap a node label whose single-line caption is
    # wider than the boundary it sits in onto up to ``node_caption_wrap`` lines,
    # so a long member name does not print across its container's border without
    # the caller shortening it by hand. A no-op (byte-identical) when
    # ``node_caption_wrap`` is 0 (the default) or no label overhangs.
    if node_caption_wrap and node_caption_wrap >= 2:
        nodes = _wrap_node_captions(nodes, boundaries, node_caption_wrap, band_groups)
    # 1.10.12 WS6: a boundary narrower than its caption grows right into free
    # space or wraps the caption (a no-op on layout() output, which is fitted).
    nodes = resolve_auto_label_sides(nodes, edges, boundaries)
    boundaries = fit_boundary_captions(
        boundaries, nodes, edges, legend_x if legend_mode != "row-below" else None
    )
    kwargs: dict[str, Any] = {
        "diagram_id": diagram_id,
        "diagram_name": diagram_name,
        "title": title,
        "boundaries": boundaries,
        "nodes": nodes,
        "flow_lines": flow_lines,
        "legend_x": legend_x,
        "legend_y_flow": legend_y_flow,
        "legend_y_legend": legend_y_legend,
        "legend_w": legend_w,
        "legend_lines": legend_lines,
        "legend_mode": legend_mode,
        "page_w": page_w,
        "page_h": page_h,
        "skin": skin,
        "flow_groups": flow_groups,
        "flow_steps": flow_steps,
        "flow_columns": flow_columns,
        "band_groups": band_groups,
        "band_group_styles": band_group_styles,
        "container_caption_wrap": container_caption_wrap,
        "membership": membership,
        "title_mode": title_mode,
        "flow_xy": flow_xy,
        "legend_xy": legend_xy,
        "has_callouts": bool(callouts),
        # 1.23.0: obstacle callouts are part of the assembled document so the
        # finishing passes route around them; the rest are added after routing.
        "obstacle_cells": "".join(callout_cell(c) for c in callouts if c.obstacle),
    }
    pinned = (
        frozenset(e.id for e in edges if e.points) if pinned_ids is None else frozenset(pinned_ids)
    )
    # ``respect_pins=True`` additionally freezes pins (never moved, still
    # obstacles); ``None``/``False`` let the finishing passes re-route them.
    frozen = pinned if respect_pins else frozenset()
    # Which legal pins keep their approach lane (no stretch to STAIR_STEP):
    # ``True`` and ``None`` keep them -- whether inferred from ``Edge.points``
    # (``pinned_ids is None``) or named explicitly (``pinned_ids=("e1", ...)``),
    # so naming a hand pin never gives it LESS protection than leaving it
    # inferred. ``False`` stretches everything; ``None`` with ``pinned_ids=()``
    # (engine/solver seeds) also opts out.
    keep = (
        frozenset()
        if respect_pins is False or (respect_pins is None and pinned_ids == ())
        else pinned
    )
    routed = _orthogonalised(edges, nodes, keep_legal=keep, step=approach_step or STAIR_STEP)
    seeds = sorted({e.id for e in edges if e.points} - pinned)
    if reroute_report is not None:
        reroute_report.extend(_pin_pull_lines(edges, routed, pinned))
    pin_routes = {e.id: e for e in routed if e.id in pinned and e.points}
    text = _assemble_document(routed=routed, **kwargs)
    # Variant A finishing (`_plan_from_text` = caption-safe + crossing-repair +
    # collinear): a greedy, whole-diagram re-route planned on the ASSEMBLED
    # document. FEAT-004 (1.13.0) replaced the G33 node-count gate (at >= 20
    # nodes every pass was skipped) with a work budget inside the planners
    # (`caption_routing._ADMISSIBLE_BUDGET`) and a NO-WORSE guard on the result:
    # the re-assembled candidate is kept only when it has no more
    # `rule_violations` errors, crossings or `container-overlap` findings than
    # the document before the plan (the G33 regression on 09-crosscloud was
    # crossings ~9 -> 19 and the SEP account grown into sibling bands). If the
    # full plan fails the guard, the crossing + collinear passes are planned
    # alone (the caption plan dropped) under the same guard; else the layout()
    # geometry is kept. An explicitly-supplied caption_plan is always honoured
    # (the caller chose it deliberately).
    if caption_safe:
        if caption_plan is not None:
            attempts = [lambda: caption_plan]
        else:
            # The one-argument call (and any caller that replaces the
            # planner) is unchanged; ``frozen`` / ``max_growth`` are passed
            # only when set.
            extra: dict[str, Any] = (
                {} if max_container_growth is None else {"max_growth": max_container_growth}
            )
            if corner_exits:
                extra["corner_exits"] = True
            attempts = [
                lambda: (
                    _plan_from_text(text, frozen, **extra)
                    if frozen or extra
                    else _plan_from_text(text)
                ),
                lambda: _plan_from_text(text, frozen, passes=_FINISH_PASSES[1:], **extra),
            ]
        base_score = None
        for attempt in attempts:
            plan = attempt()
            if plan is not None and frozen and set(plan.routes) & frozen:
                # A precomputed plan may name a pinned edge; drop those routes.
                plan = replace(
                    plan, routes={k: v for k, v in plan.routes.items() if k not in frozen}
                )
            safe = _apply_plan(plan, routed, boundaries, legend_x)
            if safe is None:
                break  # nothing to apply (a subset of the passes changes no more)
            cand_routed, cand_bounds, cand_legend_x = safe
            cand_kwargs = dict(
                kwargs,
                boundaries=cand_bounds,
                legend_x=cand_legend_x,
                nodes=_apply_wraps(plan, nodes),
            )
            candidate = _assemble_document(routed=cand_routed, **cand_kwargs)
            if caption_plan is None:
                if base_score is None:
                    base_score = _finishing_score(text)
                if not _no_worse(_finishing_score(candidate), base_score):
                    continue  # the plan made the diagram worse: drop it
            if not respect_pins:
                rerouted = sorted(pinned & set(plan.routes))
                log = logging.getLogger("rule_engine.diagram_layout")
                if seeds and set(seeds) & set(plan.routes):
                    log.debug(
                        "build_diagram re-routed engine-seeded edges: %s",
                        ", ".join(sorted(set(seeds) & set(plan.routes))),
                    )
                if rerouted and caption_plan is None:
                    cand_routed, candidate = _revert_worse_reroutes(
                        rerouted, pin_routes, cand_routed, candidate, cand_kwargs
                    )
                    rerouted = [
                        r for r in rerouted if _route_of(cand_routed, r) != _route_of(routed, r)
                    ]
                if rerouted and pinned_ids is not None:
                    log.warning(
                        "build_diagram rerouted hand-pinned edges: %s "
                        "(pass respect_pins=True to keep them)",
                        ", ".join(rerouted),
                    )
                elif rerouted:
                    # Unnamed: these may be layout()/solver seeds, not owner pins.
                    log.warning(
                        "build_diagram rerouted edges with explicit points "
                        "(hand pins or layout() seeds; not told apart): %s. Pass "
                        "pinned_ids=<hand-pinned ids> to name real pins (or () for "
                        "layout() routes), respect_pins=True to keep them",
                        ", ".join(rerouted),
                    )
                if rerouted and reroute_report is not None:
                    reroute_report.extend(rerouted)
            if growth_report is not None:
                growth_report.extend(_growth_lines(plan, routed, boundaries, max_container_growth))
            routed, kwargs, text = cand_routed, cand_kwargs, candidate
            break
    # Flow-marker hygiene (1.10.7 D37): markers are de-collided from each other
    # and slid along their own edge off any foreign edge's line, so every
    # builder (rule-engine-draw, the HA builders, hand-written layout() +
    # build_diagram scripts) gets it. Idempotent; a no-op when nothing collides.
    # Function-local import: geometry imports this module at load time.
    # 1.13.0 (lint == render): the near-source anchor of a long unpinned
    # marker is written into the file first, so draw.io draws it where lint
    # judges it and the de-collision pass starts from it.
    from rule_engine.orthogonalise import marker_hygiene_text, pin_long_marker_anchors_text

    # 1.13.0 phase 3 (item 14): emit any Callout text cells. A callout is a text
    # annotation, not a node, so it is injected after routing/finishing (it is
    # never a routing obstacle) and before the page cover, right before
    # </root>. ``callouts=()`` (default) is byte-identical.
    late = [c for c in callouts if not c.obstacle]
    if late:
        cells = "".join(callout_cell(c) for c in late)
        text = text.replace("      </root>", cells + "      </root>", 1)

    text, slid = marker_hygiene_text(pin_long_marker_anchors_text(text))
    if marker_report is not None:
        marker_report.extend(_marker_moved_lines(text, slid, edges))
    return _cover_page(text, page_w, page_h)


_EDGE_LABEL_X_RE = r'<mxCell id="{eid}"[^>]*?>\s*<mxGeometry\b[^>]*?\bx="(-?[0-9.]+)"'


def _marker_moved_lines(text: str, slid: Sequence[str], edges: Sequence[Edge]) -> list[str]:
    """``marker-moved`` lines for the explicitly placed markers in ``slid``."""
    lines: list[str] = []
    wanted = {e.id: e.label_pos for e in edges if e.label_pos is not None}
    for eid in slid:
        asked = wanted.get(eid)
        if asked is None:
            continue
        m = re.search(_EDGE_LABEL_X_RE.format(eid=re.escape(eid)), text)
        if m is None:
            continue
        final = (float(m.group(1)) + 1.0) / 2.0
        if abs(final - asked) > 1e-3:
            lines.append(f"marker-moved:{eid}:{asked:.4f}->{final:.4f}")
    return lines


#: Most re-routed pinned edges the per-edge no-worse guard re-scores; above it
#: the whole-plan guard stands alone (each probe re-assembles the document).
_PIN_GUARD_MAX = 12


def _route_of(routed: Sequence[Edge], eid: str):
    for e in routed:
        if e.id == eid:
            return (tuple(e.points), e.exit, e.entry)
    return None


def _revert_worse_reroutes(rerouted, pin_routes, cand_routed, candidate, cand_kwargs):
    """Per-edge no-worse guard (phase 3): the accepted plan moved the pinned
    edges ``rerouted``; for each (sorted) put just that edge back on its pin and
    keep the pin when the document scores no worse on (errors, crossings,
    overlaps) than the plan's. Deterministic; skipped above ``_PIN_GUARD_MAX``
    edges. Returns the possibly reverted ``(routed, text)``."""
    if len(rerouted) > _PIN_GUARD_MAX:
        logging.getLogger("rule_engine.diagram_layout").info(
            "build_diagram: %d pinned edges re-routed, per-edge guard skipped", len(rerouted)
        )
        return cand_routed, candidate
    current = _pin_guard_score(candidate)
    for eid in sorted(rerouted):
        pin = pin_routes.get(eid)
        if pin is None:
            continue
        trial = [pin if e.id == eid else e for e in cand_routed]
        text = _assemble_document(routed=trial, **cand_kwargs)
        score = _pin_guard_score(text)
        # Revert only when the pin is no worse on every component AND strictly
        # better on one: a tie keeps the plan's route (which exists to fix a
        # caption strike the score would otherwise not see).
        if (
            score is not None
            and current is not None
            and all(a <= b for a, b in zip(score, current, strict=False))
            and score != current
        ):
            cand_routed, candidate, current = trial, text, score
    return cand_routed, candidate


def _pin_guard_score(text: str) -> tuple[int, ...] | None:
    """:func:`_finishing_score` plus the caption-class findings the per-edge pin
    guard must see: an edge through its own / another node's caption and an edge
    through a container caption (01/02/03 got a worse top entry through the
    account caption). None when the document does not parse."""
    base = _finishing_score(text)
    if base is None:
        return None
    from rule_engine.drawio_model import parse_drawio
    from rule_engine.geometry import (
        build_geometry,
        check_edge_crosses_container_label,
        check_edge_crosses_label,
    )

    geo = build_geometry(parse_drawio(text.encode("utf-8"), path="<build_diagram>")[0])
    return base + (len(check_edge_crosses_label(geo)), len(check_edge_crosses_container_label(geo)))


def _finishing_score(text: str) -> tuple[int, int, int] | None:
    """``(rule_violations errors, crossings, container-overlap findings)`` of an
    assembled document, the quantities the FEAT-004 no-worse guard compares;
    None when it does not parse. Function-local imports: geometry imports this
    module."""
    from rule_engine.drawio_model import DrawioParseError, parse_drawio
    from rule_engine.geometry import (
        build_geometry,
        check_container_overlap,
        edge_crossing_stats,
        rule_violations,
    )

    try:
        pages = parse_drawio(text.encode("utf-8"), path="<build_diagram>")
    except DrawioParseError:
        return None
    if not pages:
        return None
    geo = build_geometry(pages[0])
    errors, _warnings = rule_violations(geo)
    return (len(errors), edge_crossing_stats(geo)[0], len(check_container_overlap(geo)))


def _no_worse(after: tuple[int, int, int] | None, before: tuple[int, int, int] | None) -> bool:
    """True when a finishing candidate scoring ``after`` is no worse than the
    document it replaces on every component (errors, crossings, overlaps)."""
    if after is None:
        return False
    if before is None:
        return True
    return all(a <= b for a, b in zip(after, before, strict=False))


def _build_caption_aware(call: dict[str, Any]) -> str:
    """``build_diagram(caption_aware=True)``: build the plain document and the
    caption-aware one (:func:`_caption_aware_edges`), keep the better."""
    call["caption_aware"] = False
    base = build_diagram(**call)
    pinned_ids = call["pinned_ids"]
    edges = call["edges"]
    pinned = (
        frozenset(e.id for e in edges if e.points) if pinned_ids is None else frozenset(pinned_ids)
    )
    moved = _caption_aware_edges(edges, call["nodes"], pinned)
    if moved is None:
        return base
    aware = build_diagram(**dict(call, edges=moved))
    return aware if _aware_is_better(aware, base) else base


def _caption_aware_edges(
    edges: Sequence[Edge], nodes: Sequence[Node], pinned: AbstractSet[str]
) -> list[Edge] | None:
    """``build_diagram(caption_aware=True)`` (1.24.0): ``edges`` with each
    unpinned bottom-centre exit from a below-captioned source moved to that
    source's right face (the lower band when the face already has an exit),
    or ``None`` when no edge qualifies.

    A source keeps at most two right exits (the overflow-valve limit), so a
    crowded face keeps its bottom drop. The new route steps right past the
    caption's real width (:func:`rule_engine.geometry.node_caption_box`), runs
    to the target's centre column one stair step above it and drops into its
    top centre; a target to the right of that column is reached by an L.
    shortcut: only a target whose top lies below the source caption is
    handled; anything else keeps its route.
    """
    from rule_engine.geometry import Box, node_caption_box

    by_id = {n.id: n for n in nodes}
    right: dict[str, int] = {}
    for e in edges:
        if e.exit[0] >= 1.0 and 0.0 < e.exit[1] < 1.0:
            right[e.source] = right.get(e.source, 0) + 1
    out: list[Edge] = []
    changed = False
    for e in edges:
        src, tgt = by_id.get(e.source), by_id.get(e.target)
        bottom_drop = e.exit[1] >= 1.0 and abs(e.exit[0] - 0.5) <= 0.05
        if (
            e.id in pinned
            or src is None
            or tgt is None
            or not bottom_drop
            or src.label_side != "bottom"
            or not src.label
            or right.get(e.source, 0) >= 2
        ):
            out.append(e)
            continue
        icon = Box(src.id, src.x, src.y, ICON_SIZE, ICON_SIZE)
        cap = node_caption_box(icon, src.label)
        if tgt.y - STAIR_STEP <= cap.bottom:
            out.append(e)
            continue
        # A face that already carries an exit gets the lower band, so the two
        # never share a contact (``exit-thirds`` identical is an ERROR).
        band = 0.75 if right.get(e.source, 0) else 0.5
        cy = src.y + ICON_SIZE * band
        tx = tgt.x + ICON_SIZE / 2
        x1 = math.ceil((max(icon.right, cap.right) + GRID) / GRID) * GRID
        if tx >= x1 + STAIR_STEP:
            pts: tuple[tuple[float, float], ...] = ((tx, cy),)
        else:
            y1 = tgt.y - STAIR_STEP
            pts = ((x1, cy), (x1, y1), (tx, y1))
        right[e.source] = right.get(e.source, 0) + 1
        out.append(replace(e, exit=(1.0, band), entry=(0.5, 0.0), points=pts))
        changed = True
    return out if changed else None


# Rules whose offender count the caption-aware build may not raise (1.26.0).
_AWARE_COUNT_RULES = (
    "collinear-edges",
    "detour-hook",
    "edge-on-container-border",
    "edge-escapes-container",
    "edge-bends",
)


def _lint_profile(text: str) -> tuple[dict[str, int], frozenset[str]] | None:
    """Lint a finished document in-process: offenders per rule, the blocking
    rules. ``None`` when it does not parse.
    ``companion-doc`` is left out (the text has no file beside it)."""
    from rule_engine.cli import _parse_drawio_artifacts
    from rule_engine.linter import lint

    try:
        arts = _parse_drawio_artifacts("<build_diagram>.drawio", text)
    except Exception:  # unparsable candidate: never kept
        return None
    counts: dict[str, int] = {}
    blocking: set[str] = set()
    for art in arts:
        for f in lint(art)["findings"]:
            rule = f["rule"]
            if rule == "companion-doc":
                continue
            counts[rule] = counts.get(rule, 0) + max(len(f.get("offenders") or ()), 1)
            if f["severity"] in ("ERROR", "CRITICAL"):
                blocking.add(rule)
    return counts, frozenset(blocking)


def _aware_is_better(aware: str, base: str) -> bool:
    """True when ``aware`` is strictly safer than ``base``: fewer own-caption
    cuts, no new blocking rule, no WARNING rule ``base`` lacks, no higher count
    on :data:`_AWARE_COUNT_RULES`, and no worse on :func:`_finishing_score`.
    Anything else rolls back to ``base``."""
    from rule_engine.drawio_model import parse_drawio
    from rule_engine.geometry import build_geometry, check_edge_crosses_own_label

    def cuts(text: str) -> int:
        geo = build_geometry(parse_drawio(text.encode("utf-8"), path="<build_diagram>")[0])
        return len(check_edge_crosses_own_label(geo))

    if not (
        cuts(aware) < cuts(base) and _no_worse(_finishing_score(aware), _finishing_score(base))
    ):
        return False
    pa, pb = _lint_profile(aware), _lint_profile(base)
    if pa is None or pb is None:
        return False
    (ca, ea), (cb, eb) = pa, pb
    if not ea <= eb or set(ca) - set(cb):
        return False
    return all(ca.get(r, 0) <= cb.get(r, 0) for r in _AWARE_COUNT_RULES)


def _plan_from_text(
    text: str,
    frozen: AbstractSet[str] = frozenset(),
    passes: Sequence[str] = _FINISH_PASSES,
    max_growth: int | None = None,
    corner_exits: bool = False,
):
    """:func:`_plan_core` with the container growth bound (1.19.0) and the
    corner-exit opt-in (1.23.0) applied."""
    if max_growth is None and not corner_exits:
        return _plan_core(text, frozen, passes)
    from rule_engine.plan_context import ensure_scope, plan_scope

    # A corner-exit plan runs in its own context, so no memo of a plan without
    # the fallback (an enclosing layout() scope) is reused for it.
    with plan_scope() if corner_exits else ensure_scope() as ctx:
        prev, prev_corner = ctx.max_growth, ctx.corner_exits
        ctx.max_growth = max_growth
        ctx.corner_exits = corner_exits
        try:
            return _plan_core(text, frozen, passes)
        finally:
            ctx.max_growth, ctx.corner_exits = prev, prev_corner


def _plan_core(text: str, frozen: AbstractSet[str], passes: Sequence[str]):
    """The Variant A plan for an assembled document (None when unparsable).
    ``frozen``: edge ids no pass may move (1.13.0, ``respect_pins``).
    ``passes``: which of :data:`_FINISH_PASSES` to plan (FEAT-004); each pass
    plans on the result of the previous one it runs.
    Function-local imports: geometry imports this module."""
    from rule_engine.band_caption_repair import plan_band_caption_repair_geo
    from rule_engine.caption_routing import CaptionPlan, admissible_budget, plan_caption_safe_geo
    from rule_engine.collinear_repair import plan_collinear_shift_geo
    from rule_engine.crossing_repair import plan_crossing_repair_geo
    from rule_engine.drawio_model import DrawioParseError, parse_drawio
    from rule_engine.geometry import build_geometry

    try:
        pages = parse_drawio(text.encode("utf-8"), path="<build_diagram>")
    except DrawioParseError:
        return None
    if not pages:
        return None
    kw = {"frozen": frozen} if frozen else {}
    work = build_geometry(pages[0])
    empty = CaptionPlan({}, {}, 0.0)
    caption = crossing = collinear = empty
    if "caption" in passes:
        caption, work = plan_caption_safe_geo(work, **kw)
    # 1.10.12 WS3: the final crossing-repair pass plans on the caption-safe
    # result, so a re-route it keeps never brings a caption strike back.
    if "crossing" in passes:
        with admissible_budget():
            crossing, work = plan_crossing_repair_geo(work, **kw)
    # 1.10.12 WS8: the collinear-shift pass plans on the crossing-repaired
    # result, so separating two lines never re-introduces a crossing or a
    # caption strike an earlier pass removed.
    if "collinear" in passes:
        with admissible_budget():
            collinear, work = plan_collinear_shift_geo(work, **kw)
    # 1.26.0 (PR-D 1b-B): band mode only (a no-op without a ``bandgroup-*``
    # box). Last, so a move it keeps adds no crossing to the final result.
    bandcap = empty
    if "bandcaption" in passes:
        bandcap, _ = plan_band_caption_repair_geo(work, **kw)
    if not crossing.routes and not collinear.routes and not bandcap.routes:
        return caption
    return CaptionPlan(
        routes={**caption.routes, **crossing.routes, **collinear.routes, **bandcap.routes},
        containers={**caption.containers, **crossing.containers, **collinear.containers},
        text_dx=caption.text_dx + crossing.text_dx + collinear.text_dx,
        wraps=dict(caption.wraps),
    )


def _apply_plan(
    plan,
    routed: Sequence[Edge],
    boundaries: Sequence[Boundary],
    legend_x: int,
) -> tuple[list[Edge], list[Boundary], int] | None:
    """``(edges, boundaries, legend_x)`` with ``plan``'s re-routes, grown
    containers and right-margin legend shift applied; None when it changes
    nothing."""
    if plan is None or not plan.routes:
        return None
    out: list[Edge] = []
    for e in routed:
        if e.id in plan.routes:
            exit_frac, entry_frac, pts = plan.routes[e.id]
            e = replace(e, exit=tuple(exit_frac), entry=tuple(entry_frac), points=tuple(pts))
        out.append(e)
    bounds: list[Boundary] = []
    for b in boundaries:
        g = plan.containers.get(b.id)
        if g is not None and b.parent == "1":
            b = replace(b, w=int(math.ceil(g.right - b.x)), h=int(math.ceil(g.bottom - b.y)))
        bounds.append(b)
    return out, bounds, int(math.ceil(legend_x + plan.text_dx))


def _growth_lines(
    plan, routed: Sequence[Edge], boundaries: Sequence[Boundary], limit: int | None
) -> list[str]:
    """``growth_report`` lines for ``plan`` (see :func:`build_diagram`)."""
    out: list[str] = []
    if plan is None or not plan.routes:
        return out
    tops = {b.id: b for b in boundaries if b.parent == "1"}
    for cid in sorted(plan.containers):
        g = plan.containers[cid]
        b = tops.get(cid)
        if b is None:
            out.append(f"container-growth-not-applied:{cid}")
            continue
        dw = int(math.ceil(g.right - b.x)) - b.w
        dh = int(math.ceil(g.bottom - b.y)) - b.h
        if dw <= 0 and dh <= 0:
            continue
        right, bottom = b.x + b.w - CONTAINER_PAD, b.y + b.h - CONTAINER_PAD
        by = sorted(
            eid
            for eid, (_, _, pts) in plan.routes.items()
            if any(x > right or y > bottom for x, y in pts)
        )
        out.append(f"container-grown:{cid}:+{max(dw, 0)}x+{max(dh, 0)}:edge={','.join(by) or '-'}")
        if limit is not None and max(dw, dh) > limit:
            out.append(f"growth-over-limit:{cid}")
    return out


def _apply_wraps(plan, nodes: Sequence[Node]) -> list[Node]:
    """``nodes`` with the plan's wrapped captions (1.10.12 WS2). Each node's
    OWN label is wrapped (:func:`geometry.wrap_caption`, deterministic), so a
    plan computed on a representative presentation (the HA skins) wraps every
    skin at its own best break; a label with no break point stays as is."""
    wraps = getattr(plan, "wraps", None) or {}
    if not wraps:
        return list(nodes)
    from rule_engine.geometry import wrap_caption

    out: list[Node] = []
    for n in nodes:
        if n.id in wraps:
            w = wrap_caption(n.label)
            if w is not None:
                n = replace(n, label=w)
        out.append(n)
    return out


def _caption_font(out: str, nid: str, skin: Skin | None) -> str:
    """``out`` with node ``nid``'s caption ``fontSize`` set to ``skin.label_px``
    (1.23.0, slide font model). ``label_px`` ``None`` (every default skin)
    returns ``out`` unchanged."""
    px = skin.label_px if skin is not None else None
    if px is None:
        return out
    pat = re.compile(
        r'(<mxCell\b[^>]*?\bid="' + re.escape(nid) + r'"[^>]*?\bstyle=")([^"]*)(")', re.S
    )

    def fix(m: re.Match[str]) -> str:
        style = m.group(2)
        if re.search(r"(^|;)fontSize=[0-9.]+", style):
            style = re.sub(r"(^|;)fontSize=[0-9.]+", rf"\g<1>fontSize={px:g}", style, count=1)
        else:
            style = style.rstrip(";") + f";fontSize={px:g}"
        return m.group(1) + style + m.group(3)

    return pat.sub(fix, out, count=1)


def _apply_label_side(out: str, n: Node) -> str:
    """Rewrite ``n``'s own style so its caption sits on ``n.label_side``."""
    from rule_engine.geometry.captions import label_side_style

    spat = re.compile(
        r'(<mxCell\b[^>]*?\bid="' + re.escape(n.id) + r'"[^>]*?\bstyle=")([^"]*)(")', re.S
    )
    return spat.sub(
        lambda m: m.group(1) + label_side_style(m.group(2), n.label_side) + m.group(3),
        out,
        count=1,
    )


def _render_node(n: Node, parent_id: str) -> str:
    """``n``'s cell XML. A multi-line caption (a wrapped label) is written with
    ``&#10;`` line breaks: a raw newline inside an XML attribute value is
    normalised to a space by every XML parser (draw.io included), so the wrap
    would silently vanish. Renderers that escape the label (or not) are all
    covered; a one-line label is emitted byte-identically."""
    out = n.render(n, parent_id)
    if n.label_side not in ("bottom", "auto"):
        out = _apply_label_side(out, n)
    # 1.13.0 phase 3 (items 14/15e): a CUSTOM ``render=`` callable that does not
    # call ``overlay_suffix`` (the SEP 01 / 12 builders used bespoke renderers)
    # drops the ``scope=`` / ``external=1`` tokens the ``scope-placement`` lint
    # reads from the model. Carry them over: when the node declares a scope /
    # external and the rendered style string lacks the token, inject it into the
    # node's own ``style="…"`` attribute. A renderer that already emitted the
    # token (via ``overlay_suffix``) is unchanged (byte-identical).
    if n.scope or n.external:
        inject = ""
        if n.scope and "scope=" not in out:
            inject += f";scope={n.scope}"
        if n.external and "external=1" not in out:
            inject += ";external=1"
        if inject:
            spat = re.compile(
                r'(<mxCell\b[^>]*?\bid="' + re.escape(n.id) + r'"[^>]*?\bstyle=")([^"]*)(")', re.S
            )
            out = spat.sub(lambda m: m.group(1) + m.group(2) + inject + m.group(3), out, count=1)
    if "\n" not in n.label:
        return out
    pat = re.compile(
        r'(<mxCell\b[^>]*?\bid="' + re.escape(n.id) + r'"[^>]*?\bvalue=")([^"]*)(")', re.S
    )
    return pat.sub(
        lambda m: m.group(1) + m.group(2).replace("\n", "&#10;") + m.group(3), out, count=1
    )


def caption_safe_plan(
    *,
    boundaries: Sequence[Boundary],
    nodes: Sequence[Node],
    edges: Sequence[Edge],
    flow_lines: Sequence[str],
    legend_x: int,
    legend_y_flow: int = 120,
    legend_y_legend: int = 360,
    legend_w: int | None = None,
    legend_lines: Sequence[str] | None = None,
    legend_mode: str = "stack",
):
    """Compute the Variant A plan (:class:`rule_engine.caption_routing.CaptionPlan`)
    for a diagram without emitting it.

    A builder that renders ONE geometry under several skins (the HA examples,
    whose four providers must stay geometry-identical) computes the plan once
    on a representative presentation — the widest node labels and container
    captions any skin draws — and passes it to every :func:`build_diagram` call
    as ``caption_plan``. A route that clears the widest caption clears every
    skin's caption."""
    routed = _orthogonalised(edges, nodes)
    text = _assemble_document(
        diagram_id="plan",
        diagram_name="plan",
        title="plan",
        boundaries=boundaries,
        nodes=nodes,
        routed=routed,
        flow_lines=flow_lines,
        legend_x=legend_x,
        legend_y_flow=legend_y_flow,
        legend_y_legend=legend_y_legend,
        legend_w=legend_w,
        legend_lines=legend_lines,
        legend_mode=legend_mode,
        page_w=0,
        page_h=0,
    )
    return _plan_from_text(text)


def _is_filled(style: str) -> bool:
    """True when a boundary style paints an opaque fill (absent ``fillColor`` is
    draw.io's default white)."""
    m = re.search(r"(?:^|;)fillColor=([^;]*)", style)
    return m is None or m.group(1).strip().lower() not in ("none", "")


_AUTO_SIDE_ORDER = ("bottom", "right", "top", "left")


def _contact_faces(contact: tuple[float, float]) -> set[str]:
    """The icon faces an ``exit`` / ``entry`` fraction touches (a corner is two)."""
    fx, fy = contact
    faces = set()
    if fx >= 0.999:
        faces.add("right")
    if fx <= 0.001:
        faces.add("left")
    if fy >= 0.999:
        faces.add("bottom")
    if fy <= 0.001:
        faces.add("top")
    return faces


def _boxes_overlap(a, b) -> bool:
    return a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom


def _polyline_hits(poly: Sequence[tuple[float, float]], cap) -> bool:
    from rule_engine.geometry import segment_crosses_box

    return any(segment_crosses_box(p, q, cap) for p, q in zip(poly, poly[1:], strict=False))


def resolve_auto_label_sides(
    nodes: Sequence[Node], edges: Sequence[Edge], boundaries: Sequence[Boundary]
) -> list[Node]:
    """``nodes`` with every ``label_side="auto"`` replaced by a concrete side
    (1.24.0, opt-in). ``nodes`` is returned unchanged when none is ``auto``.

    A node takes the first of ``bottom``, ``right``, ``top``, ``left`` whose
    icon face carries no contact of an incident edge, whose caption box is
    struck by no incident edge, and (for a side other than ``bottom``) whose
    caption box overlaps no other icon or caption and lies inside the tightest
    boundary holding the icon. No side qualifies: ``bottom``. Nodes are taken in
    input order and a node already settled counts at its chosen side, so the
    result is deterministic. shortcut: only incident edges are tested, a foreign
    edge through the caption is left to the lint; upgrade with that pass."""
    if not any(n.label_side == "auto" for n in nodes):
        return list(nodes)
    from rule_engine.geometry import Box, caption_lines
    from rule_engine.geometry.captions import side_caption_box

    pos: dict[str, tuple[float, float]] = {n.id: (n.x, n.y) for n in nodes}
    faces: dict[str, set[str]] = {n.id: set() for n in nodes}
    polys: dict[str, list[list[tuple[float, float]]]] = {n.id: [] for n in nodes}
    for e in edges:
        poly = _edge_polyline(e, pos)
        for nid, contact in ((e.source, e.exit), (e.target, e.entry)):
            if nid in faces:
                faces[nid] |= _contact_faces(contact)
                polys[nid].append(poly)
    icons = {
        n.id: Box(n.id, n.x, n.y, ICON_SIZE, ICON_SIZE, font_px_of(_LABEL_STYLE)) for n in nodes
    }
    side = {n.id: "bottom" if n.label_side == "auto" else n.label_side for n in nodes}
    label = {n.id: n.label for n in nodes}

    def caption(nid: str):
        return (
            side_caption_box(icons[nid], label[nid], side[nid])
            if caption_lines(label[nid])
            else None
        )

    def fits(nid: str, cap) -> bool:
        for other in icons:
            if other == nid:
                continue
            oc = caption(other)
            if _boxes_overlap(cap, icons[other]) or (oc is not None and _boxes_overlap(cap, oc)):
                return False
        icon = icons[nid]
        holders = [
            b
            for b in boundaries
            if b.x <= icon.x
            and b.y <= icon.y
            and icon.right <= b.x + b.w
            and icon.bottom <= b.y + b.h
        ]
        if not holders:
            return True
        b = min(holders, key=lambda h: (h.w * h.h, h.id))
        return b.x <= cap.x and b.y <= cap.y and cap.right <= b.x + b.w and cap.bottom <= b.y + b.h

    def usable(nid: str, cand: str) -> bool:
        if cand in faces[nid]:
            return False
        cap = side_caption_box(icons[nid], label[nid], cand)
        if any(_polyline_hits(poly, cap) for poly in polys[nid]):
            return False
        return cand == "bottom" or fits(nid, cap)

    for n in nodes:
        if n.label_side != "auto" or not caption_lines(n.label):
            continue
        for cand in _AUTO_SIDE_ORDER:
            if usable(n.id, cand):
                side[n.id] = cand
                break
        else:
            side[n.id] = "bottom"
    return [replace(n, label_side=side[n.id]) if n.label_side == "auto" else n for n in nodes]


def _edge_polyline(e: Edge, boxes: dict[str, tuple[float, float]]) -> list[tuple[float, float]]:
    s, t = boxes.get(e.source), boxes.get(e.target)
    if s is None or t is None:
        return []
    return (
        [(s[0] + e.exit[0] * ICON_SIZE, s[1] + e.exit[1] * ICON_SIZE)]
        + [(p[0], p[1]) for p in e.points]
        + [(t[0] + e.entry[0] * ICON_SIZE, t[1] + e.entry[1] * ICON_SIZE)]
    )


def _segment_meets_rect(p, q, x0: float, y0: float, x1: float, y1: float) -> bool:
    """True when the axis-aligned segment ``p``-``q`` touches the closed rectangle."""
    lo_x, hi_x = sorted((p[0], q[0]))
    lo_y, hi_y = sorted((p[1], q[1]))
    return lo_x <= x1 and hi_x >= x0 and lo_y <= y1 and hi_y >= y0


def _edge_slots(
    boundaries: Sequence[Boundary],
    nodes: Sequence[Node],
    edges: Sequence[Edge],
    membership: Mapping[str, str] | None = None,
) -> tuple[dict[str, int], set]:
    """Choose where each edge sits in draw order so it renders BENEATH vertices.

    draw.io paints the model depth-first in document order. Boundaries are flat
    on the root layer and each node is a child of its tightest boundary (Wave C),
    so a node paints right after its boundary's fill, and an edge listed after
    the boundaries paints above every node — which is why the caption background
    (``labelBackgroundColor``) never masked a line (1.10.12 WS2, defect C1).

    Each edge gets the EARLIEST slot that is still above every filled boundary
    its polyline touches: slot ``-1`` (root layer, before every boundary) when it
    touches no filled one, else slot ``k`` — the first child of the last such
    boundary ``k`` in emission order, so it paints over that fill but beneath
    that boundary's nodes and every node painted after it. Unfilled boundaries
    (``fillColor=none``) may paint over an edge: only their border and caption.

    Returns ``({edge_id: slot}, masked_node_ids)``: the masked nodes are those
    painted after an edge that crosses their caption, whose caption background
    is set to the local fill so the line passes behind the name."""
    from rule_engine.geometry import Box, caption_lines, segment_crosses_box

    boxes: dict[str, tuple[float, float]] = {n.id: (n.x, n.y) for n in nodes}
    filled = [(i, b) for i, b in enumerate(boundaries) if _is_filled(_boundary_style(b))]
    from rule_engine.geometry.captions import side_caption_box

    captions = {
        n.id: side_caption_box(
            Box(n.id, n.x, n.y, ICON_SIZE, ICON_SIZE, font_px_of(_LABEL_STYLE)),
            n.label,
            n.label_side,
        )
        for n in nodes
        if caption_lines(n.label)
    }
    slots: dict[str, int] = {}
    masked: set = set()
    for e in edges:
        poly = _edge_polyline(e, boxes)
        slot = -1
        for i, b in filled:
            if any(
                _segment_meets_rect(p, q, b.x, b.y, b.x + b.w, b.y + b.h)
                for p, q in zip(poly, poly[1:], strict=False)
            ):
                slot = max(slot, i)
        slots[e.id] = slot
        for nid, cap in captions.items():
            # R2 (1.11.0, ENG-R2): mask ANY node whose caption this edge's
            # polyline crosses — including an UNRELATED node's caption, not only
            # the edge's own source/target, and regardless of the node's host
            # boundary. ``_assemble_document`` emits every node AFTER every edge
            # (slot -1 edges, then boundaries, then flow-groups, then slot k
            # edges, then nodes), so in draw.io document order a caption always
            # paints OVER the edge; the remaining gap was simply not giving the
            # crossed caption an opaque ``labelBackgroundColor``. The old
            # ``host.get(nid) < slot`` guard skipped captions whose host boundary
            # painted before the edge's slot, leaving them unmasked even though
            # the node itself paints last — the defect the owner flagged on 02
            # (edge 8 under a caption). Dropping the guard sets the opaque
            # background on every genuinely-crossed caption; it is byte-inert
            # where no edge crosses a caption.
            if any(segment_crosses_box(p, q, cap) for p, q in zip(poly, poly[1:], strict=False)):
                masked.add(nid)
    return slots, masked


def _with_callout_line(legend_body: Sequence[str], has_callouts: bool) -> tuple[str, ...]:
    """1.21.0: a drawn callout is an ``overlay=callout`` cell, so the Legend must
    name the term (``overlay-legend-coverage``); add the standard line if absent."""
    if has_callouts and not any(line.split("=")[0].strip() == "callout" for line in legend_body):
        return (*legend_body, CALLOUT_LEGEND_LINE)
    return tuple(legend_body)


def _assemble_document(
    *,
    diagram_id: str,
    diagram_name: str,
    title: str,
    boundaries: Sequence[Boundary],
    nodes: Sequence[Node],
    routed: Sequence[Edge],
    flow_lines: Sequence[str],
    legend_x: int,
    legend_y_flow: int,
    legend_y_legend: int,
    legend_w: int | None,
    legend_lines: Sequence[str] | None,
    legend_mode: str,
    page_w: int,
    page_h: int,
    skin: Skin | None = None,
    flow_groups: Sequence[tuple[str, Sequence[str]]] = (),
    flow_steps: str = "box",
    flow_columns: int | None = None,
    band_groups: Sequence[tuple[str, Sequence[str]]] = (),
    band_group_styles: dict | None = None,
    container_caption_wrap: int = 0,
    membership: Mapping[str, str] | None = None,
    title_mode: str = "visible",
    flow_xy: tuple[int, int] | None = None,
    legend_xy: tuple[int, int] | None = None,
    has_callouts: bool = False,
    obstacle_cells: str = "",
) -> str:
    """Emit the ``.drawio`` document for already-routed edges (no hygiene)."""
    nodes = _overlay_labelled(nodes)
    # 1.14.0 (RE-FB-002): role tokens + badges for look-alike glyphs.
    nodes = _resolve_role_badges(nodes, title)
    parts: list[str] = []
    parts.append(
        f'<mxfile host="app.diagrams.net" agent="rule-engine golden-example" version="24.0.0">\n'
        f'  <diagram id="{diagram_id}" name="{diagram_name}">\n'
        f'    <mxGraphModel dx="1200" dy="800" grid="1" gridSize="{GRID}" guides="1" '
        'tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" '
        f'pageWidth="{page_w}" pageHeight="{page_h}" math="0" shadow="0">\n'
        "      <root>\n"
        '        <mxCell id="0" />\n'
        '        <mxCell id="1" parent="0" />\n\n'
    )
    parts.append(
        title_cell(
            title,
            hidden=title_mode == "metadata",
            font_px=skin.title_px if skin is not None else None,
        )
    )
    parts.append("\n")
    # R3 (1.11.0, ENG-R3): the light-grey logical-group boxes (WS2) are purely
    # DECORATIVE context frames (``fillColor=none``). Emit them at the very BACK
    # — before every edge and every boundary — so that EVERY edge, including a
    # slot -1 edge on the root layer, paints OVER the group box. Previously they
    # were emitted after the boundaries and after the slot -1 edges, so the box's
    # grey border/caption overdrew a slot -1 edge's line on its turn (the owner's
    # "edge 8 overlapped the Workers box" on 02). Being ``fillColor=none`` the box
    # never hides a node or an edge — only its thin border and caption draw — so
    # putting it at the back keeps those edges legible with no node occlusion.
    # No-op (byte-inert) when there are no flow groups.
    if flow_groups:
        parts.append(flow_group_cells(flow_groups, nodes))
        parts.append("\n")
    # 1.13.0 (regional-band): captioned band-group boxes. Emitted at the BACK
    # (with the decorative flow groups) so every member node and edge paints
    # OVER the box; unlike a flow group it is sized to show its FULL caption.
    # No-op (byte-inert) when there are no band groups.
    if band_groups:
        parts.append(band_group_cells(band_groups, nodes, band_group_styles, boundaries))
        parts.append("\n")
    # Edges beneath vertices (1.10.12 WS2): each edge is emitted either on the
    # root layer BEFORE every boundary (slot -1) or as the FIRST child of the
    # last filled boundary it touches (listed after the boundary cells, before
    # the node cells, with boundary-relative waypoints). A node painted after an
    # edge that crosses its caption gets the local fill as caption background,
    # so the line passes behind the service name instead of striking it.
    slots, masked = _edge_slots(boundaries, nodes, routed, membership)
    if masked:
        nodes = [
            replace(n, label_bg=_local_background(n, boundaries)) if n.id in masked else n
            for n in nodes
        ]
    for e in routed:
        if slots.get(e.id, -1) < 0:
            parts.append(edge_cell(e, skin=skin))
    parts.append("\n")
    for b in _clear_container_captions(boundaries, nodes, routed, container_caption_wrap):
        parts.append(boundary_cell(b))
        parts.append(boundary_marker_cells(b))
    parts.append("\n")
    for e in routed:
        k = slots.get(e.id, -1)
        if k >= 0:
            b = boundaries[k]
            parts.append(edge_cell(e, parent=b.id, origin=(b.x, b.y), skin=skin))
    parts.append("\n")
    # Wave C: emit each node as a structural child of its tightest enclosing
    # boundary (``parent=<id>`` + geometry relative to the host origin), so
    # membership is checkable (Theme 27). A node contained by no boundary keeps
    # parent="1". Absolute positions are unchanged — draw.io resolves a child's
    # relative geometry back to the same pixels — so render and lint are identical
    # (proven by the Wave C spike).
    _host = _node_membership(nodes, boundaries, membership)
    for n in nodes:
        hb = _host.get(n.id)
        if hb is None:
            parts.append(_caption_font(_render_node(n, "1"), n.id, skin))
            parts.append(overlay_ring_cell(n))
            parts.append(role_badge_cell(n))
            parts.append(attachment_cells(n))
            parts.append(node_marker_cells(n))
        else:
            host_id, hx, hy = hb
            rel = replace(n, x=n.x - hx, y=n.y - hy)
            parts.append(_caption_font(_render_node(rel, host_id), n.id, skin))
            # 1.13.0: the overlay's visible shape channel (a ring cell).
            parts.append(overlay_ring_cell(n, host_id, (hx, hy)))
            parts.append(role_badge_cell(n, host_id, (hx, hy)))
            parts.append(attachment_cells(n, host_id, (hx, hy)))
            parts.append(node_marker_cells(n, host_id, (hx, hy)))
    parts.append("\n")

    # Size each text box from its content plus uniform padding so no line is
    # clipped or abuts the border. Height: one 12px line ~= 16px of leading, plus
    # one grid step of padding top and bottom. Width: wide enough that the
    # LONGEST line across BOTH the Flow and Legend boxes fits WITHOUT wrapping,
    # then the SAME width is applied to both so the pair reads as one aligned
    # block (diagram-standards → Legend/Flow furniture). ~5.6px per 12px glyph +
    # 2× the grid-step inner padding, rounded up to the grid.
    furniture_px = skin.font_px if skin is not None else 12.0
    # 1.22.0 (slide, opt-in): measure wrapped text with the conservative caption
    # advance (7.0px / 12px) rather than the tight 5.6px appearance estimate.
    adv = char_w if skin is not None and skin.measured_text else furniture_char_w

    #: usable characters per line at a given box width (glyph ~5.6px + padding).
    def _chars_per_line(width: int) -> int:
        return max(1, int((width - 2 * GRID) / adv(furniture_px)))

    def _text_h(lines: Sequence[str], width: int | None = None) -> int:
        # One 12px line ~= 16px of leading, plus one grid step of padding top and
        # bottom. When a narrow ``width`` is set, a line longer than the box wraps,
        # so count the wrapped visual lines (the box grows taller, not wider).
        if width is None:
            visual = len(list(lines))
        else:
            cpl = _chars_per_line(width)
            visual = sum(max(1, -(-len(s) // cpl)) for s in lines)
        return math.ceil(visual * scaled(16, furniture_px)) + 2 * GRID

    def _text_w(*line_groups: Sequence[str]) -> int:
        longest = max((len(s) for grp in line_groups for s in grp), default=20)
        # ~5.6px per 12px glyph (measured against the reference) + one grid step
        # of inner padding each side; rounded up to the grid. Tight to content so
        # the box is only as wide as its longest line, not oversized.
        raw = int(longest * adv(furniture_px)) + 2 * GRID
        return int(-(-raw // GRID) * GRID)  # round up to a grid multiple

    def _flow_split(lines: Sequence[str], n: int) -> list[list[str]]:
        """Split a ``Flow`` cell's lines into ``n`` balanced side-by-side columns.

        Line 0 is the ``Flow`` header; it leads the FIRST column. The remaining
        (marker) lines are distributed round-robin-balanced so each column holds
        ``ceil`` or ``floor`` of them and the ascending order reads top-to-bottom
        within a column, left-to-right across columns. Every marker line is kept
        (so ``flow-legend`` coverage holds); every column repeats the ``Flow``
        header so the parser (`cli._FLOW_HEADING`) reads each column's lines into
        the aggregated Flow legend. ``n == 1`` returns the single original list.
        """
        lines = list(lines)
        if n <= 1 or len(lines) <= 1:
            return [lines]
        header, markers = lines[0], lines[1:]
        n = min(n, len(markers)) or 1
        per = -(-len(markers) // n)  # ceil
        cols: list[list[str]] = []
        for i in range(n):
            chunk = markers[i * per : (i + 1) * per]
            if not chunk and cols:
                break
            cols.append([header] + chunk)
        return cols

    def _emit_flow_columns(x: int, y: int, row_h: int | None = None) -> int:
        """Emit the Flow box as ``flow_columns`` side-by-side text cells.

        Returns the x just past the right edge of the last column. The first
        column keeps id ``flow-legend`` (the cell the parser/linter read first);
        continuation columns are ``flow-legend-2 ...`` and also lead with the
        ``Flow`` header, so the aggregating parser unions every marker line.

        When ``row_h`` is given (the horizontal ``row-below`` arrangement, where
        the Flow columns and the Legend sit side-by-side in one row), every
        column is emitted at that COMMON height so the whole row shares one flat
        bottom edge; shorter columns gain bottom whitespace. ``row_h is None``
        (the Mode-A vertical stack) keeps each column's own per-content height,
        so that path stays byte-identical."""
        cols = _flow_split(flow_lines, flow_columns or 1)
        cur_x = x
        for i, col in enumerate(cols):
            cw = legend_w if legend_w is not None else _text_w(col)
            ch = row_h if row_h is not None else _text_h(col, legend_w)
            cid = "flow-legend" if i == 0 else f"flow-legend-{i + 1}"
            parts.append(text_cell(cid, col, cur_x, y, cw, ch, skin=skin))
            cur_x += cw + GRID
        return cur_x - GRID

    #: Multi-column Flow is active only when a caller asked for >1 columns and
    #: the Flow box is actually drawn on canvas (not ``flow_steps='document'``).
    _multi_col = flow_columns is not None and flow_columns > 1 and flow_steps != "document"

    # A caller may extend the standard Legend (e.g. a diagram that uses an
    # overlay marker must document it — ``overlay-legend-coverage``).
    # Without an explicit list the Legend names only the boundaries drawn
    # (:func:`legend_lines_for`, 1.10.7).
    legend_body = (
        legend_lines_for(boundaries)
        if legend_lines is None
        else _drop_undrawn_boundary_lines(legend_lines, boundaries)
    )
    legend_body = _with_callout_line(legend_body, has_callouts)
    legend_body = _with_edge_mode_lines(legend_body, routed, legend_lines is None)
    flow_lines = _with_flow_header(flow_lines, flow_steps)
    if flow_steps == "document":
        # 1.13.0: document mode never drops the Flow silently. The Flow slot
        # holds an index pointing at the companion ``## Flow`` section
        # (:func:`document_flow_index`), and the Legend's marker line points
        # there too; layout is otherwise box mode.
        flow_lines = document_flow_index(flow_lines, diagram_name)
        legend_body = tuple(
            DOCUMENT_MARKER_LEGEND_LINE if line == _BOX_MARKER_LEGEND_LINE else line
            for line in legend_body
        )
    # A caller may pin a narrower ``legend_w`` (the Flow/Legend blocks then wrap
    # and grow taller instead of running wide into the diagram body); otherwise
    # size to the longest line with no wrap.
    box_w = legend_w if legend_w is not None else _text_w(flow_lines, legend_body)
    flow_h = _text_h(flow_lines, legend_w)
    legend_h = _text_h(legend_body, legend_w)
    # 1.11.0 WS2 panel mode: the Flow box is drawn as a FULL-HEIGHT furniture
    # strip down the right margin (the hand-drawn "steps panel") rather than a
    # tight box. Presentation only — same right-margin x as the stacked box, so
    # no node moves and _cover_page grows the page if the strip runs tall. Only
    # flow_steps=="panel" takes it; box/document are byte-identical.
    _panel = flow_steps == "panel"
    if legend_mode == "row-below":
        # Theme 43 Mode B: a physically wide-and-short diagram puts the two boxes
        # SIDE-BY-SIDE below the body, as a horizontal row whose RIGHT edge aligns
        # to the body's right edge (``legend_x`` is passed as that right edge minus
        # the row width). Flow sits left, Legend right, both at ``legend_y_flow``.
        # Keeping the row below (not right of) the body means the legend never
        # drives the canvas width, so a flow raster stays under its 1600px budget.
        flow_x, flow_y = flow_xy if flow_xy else (legend_x, legend_y_flow)
        legend2_x = int(legend_x + box_w + GRID)
        legend2_y = legend_y_flow
        if legend_xy:
            legend2_x, legend2_y = legend_xy
        if _multi_col:
            # The Flow columns run left-to-right from flow_x; the Legend follows
            # one grid step past the last column so the block stays one aligned row.
            # Equal-height row (owner finding, 1.11.0): the Flow columns and the
            # Legend are a horizontal row, so every box renders at a COMMON
            # height = the tallest natural box in the row. Shorter boxes gain
            # bottom whitespace and the whole row shares one flat bottom edge.
            cols = _flow_split(flow_lines, flow_columns or 1)
            row_h = max(
                max((_text_h(c, legend_w) for c in cols), default=flow_h),
                legend_h,
            )
            right = _emit_flow_columns(flow_x, flow_y, row_h=row_h)
            parts.append(
                text_cell(
                    "legend",
                    legend_body,
                    legend2_x if legend_xy else int(right + GRID),
                    legend2_y,
                    box_w,
                    row_h,
                    skin=skin,
                )
            )
        else:
            # Equal-height row (owner finding, 1.11.0): Flow and Legend sit
            # side-by-side, so both render at the common max height.
            row_h = max(flow_h, legend_h)
            parts.append(
                text_cell("flow-legend", flow_lines, flow_x, flow_y, box_w, row_h, skin=skin)
            )
            parts.append(
                text_cell("legend", legend_body, legend2_x, legend2_y, box_w, row_h, skin=skin)
            )
    else:
        # Mode A (default, stack): the Legend stacks BELOW the Flow box. A caller's
        # ``legend_y_legend`` is a hint, not a guarantee: a long Flow list (or a
        # pinned narrow width, which makes it wrap taller) can grow past it and the
        # two boxes would overlap — silently, because neither is a node, so no
        # geometry rule would catch it. Push the Legend down to clear the Flow box
        # by one grid step.
        flow_x, flow_y = flow_xy if flow_xy else (legend_x, legend_y_flow)
        if _multi_col:
            # Multi-column Flow (FEAT-001 B / G22): the columns run left-to-right
            # at legend_y_flow; the Legend stacks below the TALLEST column so it
            # never overlaps a column. box_w (the single-box width) is unused for
            # the Flow block here but still sizes the Legend below it.
            cols = _flow_split(flow_lines, flow_columns or 1)
            tallest = max((_text_h(c, legend_w) for c in cols), default=flow_h)
            _emit_flow_columns(flow_x, flow_y)
            legend_y = max(legend_y_legend, flow_y + tallest + GRID)
            leg_x, leg_y = legend_xy if legend_xy else (legend_x, legend_y)
            parts.append(text_cell("legend", legend_body, leg_x, leg_y, box_w, legend_h, skin=skin))
        else:
            # 1.13.0 phase 3 (item 14): in DOCUMENT mode the Flow box is a short
            # index (a few lines), so a caller's ``legend_y_legend`` computed
            # from the full step list (SEP 09 passed ~900px, sized for 28 steps)
            # would push the Legend far below the short index and open a
            # ``canvas-quality empty-rectangle`` hole. Size the offset from the
            # index's real height instead — the caller value becomes a HINT
            # capped at the computed position, not a minimum. Box/panel modes
            # keep the caller value as a minimum (byte-identical).
            computed_legend_y = flow_y + flow_h + GRID
            if flow_steps == "document":
                legend_y = computed_legend_y
            else:
                legend_y = max(legend_y_legend, computed_legend_y)
            # Panel mode: stretch the Flow box into a full-height furniture strip
            # (top of the Flow slot down to one container-pad above the page
            # bottom), never shorter than its natural text height. box/document
            # keep flow_h exactly, so their output is byte-identical.
            flow_box_h = flow_h
            if _panel:
                flow_box_h = max(flow_h, int(page_h - flow_y - CONTAINER_PAD))
                legend_y = max(legend_y_legend, flow_y + flow_box_h + GRID)
            parts.append(
                text_cell("flow-legend", flow_lines, flow_x, flow_y, box_w, flow_box_h, skin=skin)
            )
            leg_x, leg_y = legend_xy if legend_xy else (legend_x, legend_y)
            parts.append(text_cell("legend", legend_body, leg_x, leg_y, box_w, legend_h, skin=skin))
    parts.append(obstacle_cells)  # "" unless an obstacle callout is drawn
    parts.append("      </root>\n    </mxGraphModel>\n  </diagram>\n</mxfile>\n")
    return "".join(parts)


_PAGE_SIZE_RE = re.compile(r'pageWidth="(\d+)" pageHeight="(\d+)"')


def _cover_page(text: str, page_w: int, page_h: int) -> str:
    """Grow ``pageWidth`` / ``pageHeight`` so the page covers everything drawn.

    1.10.12 WS1 (defect C14): a caller's page size is an estimate made before
    the text boxes were sized and the edges routed, so a long Flow list or a
    wide caption could end below / right of the page (SEP 05: pageHeight 602
    vs a content bottom of 750). The finished document is measured with the
    linter's own parser (:func:`rule_engine.geometry.content_bbox`) and each
    axis is raised, never lowered, to the content edge plus one container pad,
    rounded up to the grid. A page that already covers its content is left
    byte-identical."""
    from rule_engine.drawio_model import DrawioParseError, parse_drawio
    from rule_engine.geometry import build_geometry, content_bbox

    try:
        pages = parse_drawio(text.encode("utf-8"), path="<build_diagram>")
    except DrawioParseError:
        return text
    if not pages:
        return text
    bb = content_bbox(build_geometry(pages[0]))
    if bb is None:
        return text

    def _cover(current: int, edge: float) -> int:
        if current >= edge:
            return current
        need = math.ceil(edge) + CONTAINER_PAD
        return int(-(-need // GRID) * GRID)

    new_w, new_h = _cover(page_w, bb.right), _cover(page_h, bb.bottom)
    if (new_w, new_h) == (page_w, page_h):
        return text
    return _PAGE_SIZE_RE.sub(f'pageWidth="{new_w}" pageHeight="{new_h}"', text, count=1)


__all__ = [
    "comb_edges",
    "comb_routes",
    "ICON_SIZE",
    "GRID",
    "COL_STEP",
    "ROW_STEP",
    "CONTAINER_PAD",
    "STACK_BOUNDARY_STROKE",
    "NETWORK_BOUNDARY_STROKE",
    "Node",
    "Edge",
    "Boundary",
    "IconRenderer",
    "peering_legs",
    "Callout",
    "callout_cell",
    "measure_callout",
    "container_style",
    "builtin_icon",
    "embed_oci_stencil",
    "OciStencilIcon",
    "OciStencilError",
    "title_cell",
    "boundary_cell",
    "edge_cell",
    "text_cell",
    "legend_lines_for",
    "build_diagram",
    "caption_safe_plan",
    "fit_boundary_captions",
    "EMPHASIS_HIGHLIGHT_WIDTH",
    "EMPHASIS_LEGEND_LINES",
    "EMPHASIS_MUTED_OPACITY",
    "EMPHASIS_TERMS",
    "OVERLAY_LEGEND_LINES",
    "OVERLAY_TERMS",
    "check_emphasis",
    "check_overlay_label",
    "emphasis_legend_lines",
    "emphasis_suffix",
    "overlay_legend_lines",
    "edge_mode_legend_lines",
    "EDGE_MODES",
    "overlay_ring_cell",
    "attachment_cells",
    "boundary_marker_cells",
    "marker_cells",
    "node_marker_cells",
    "role_badge_cell",
    "document_flow_index",
    "flow_companion_section",
    "DOCUMENT_MARKER_LEGEND_LINE",
]
