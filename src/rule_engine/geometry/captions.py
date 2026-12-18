"""Geometry: captions (split from the former rule_engine/geometry.py)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from rule_engine import text_metrics as _tm
from rule_engine.geometry.model import (
    CAPTION_LINE_H,
    GRID,
    LABEL_BAND,
    Box,
    DiagramGeometry,
    _box_inside,
)
from rule_engine.geometry.orthogonal import Point


def caption_lines(label: str) -> list[str]:
    """Return the non-empty rendered lines of a node caption.

    ``<br>`` / ``<br/>`` become line breaks, every other tag is removed and HTML
    entities are unescaped, so a raw ``value`` and the parser's decoded label
    yield the same lines (:func:`rule_engine.text_metrics.text_lines`)."""
    return _tm.text_lines(label)


def node_caption_box(box: Box, label: str, label_band: float = LABEL_BAND) -> Box:
    """Return the caption rectangle draw.io renders under a node's icon.

    The caption (``verticalLabelPosition=bottom``) is centred on the icon and
    is as wide as its longest line — estimated at :data:`_CAPTION_TEXT_CHAR_W`
    (7.0px/char at the 12px font, a conservative ceiling) — but never narrower
    than the icon. It starts at the icon bottom and is ``label_band`` tall plus
    16px for every further line (:func:`caption_band`, 1.10.12). A wide
    caption ("Amazon QuickSight dashboards") overhangs its 78px icon on both
    sides; the icon-width band (:func:`Box.footprint`) cannot see an edge
    cutting through that overhang (1.10.7)."""
    lines = caption_lines(label)
    longest = max((len(ln) for ln in lines), default=0)
    w = max(box.w, longest * _tm.char_w(box.font_px))
    h = caption_band(label, label_band, box.font_px)
    return Box(box.id, box.x + box.w / 2.0 - w / 2.0, box.bottom, w, h, box.font_px)


def _num(style: str, key: str) -> float:
    try:
        return float(_style_value(style, key) or 0.0)
    except ValueError:
        return 0.0


def caption_box(
    geo: DiagramGeometry,
    nid: str,
    label_band: float = LABEL_BAND,
    *,
    text_only: bool = False,
) -> Box | None:
    """The caption rectangle of node ``nid``, read from its own style (1.23.0).

    One caption model for every lint and finishing check. A node whose style has
    no label-position token (every builder node, every shipped fixture) gets
    exactly :func:`node_caption_box`: below the icon, centred, never narrower
    than the icon. The tokens read, only when ``verticalLabelPosition`` is set
    (a bare ``spacingTop`` on an icon is not a caption offset, FB-120):

    * ``verticalLabelPosition`` ``bottom`` (default) / ``top`` / ``middle``;
    * ``labelPosition`` ``center`` (default) / ``left`` / ``right`` (beside the
      icon);
    * ``spacingTop`` / ``spacingBottom`` (the gap kept from the icon, below /
      above), ``align`` (``center`` default, ``left`` / ``right`` anchor a
      centred caption wider than the icon to that edge).

    ``text_only`` drops the icon-width floor (the text's own extent, as
    :func:`rule_engine.geometry.edges.caption_text_box`). ``None`` when ``nid``
    is not a node of ``geo``.

    shortcut: the text height is the caption band even for ``middle``, and a
    ``left`` / ``right`` caption is not clipped to the page; upgrade if a
    diagram needs it."""
    box = geo.nodes.get(nid)
    if box is None:
        return None
    label = geo.node_labels.get(nid, "")
    style = geo.node_styles.get(nid, "") if geo.node_styles else ""
    vlp = (_style_value(style, "verticalLabelPosition") or "").strip().lower()
    if not vlp:
        if text_only:
            lines = caption_lines(label)
            longest = max((len(ln) for ln in lines), default=0)
            text_w = longest * _tm.char_w(box.font_px)
            h = caption_band(label, label_band, box.font_px)
            return Box(nid, box.x + box.w / 2.0 - text_w / 2.0, box.bottom, text_w, h, box.font_px)
        return node_caption_box(box, label, label_band)
    return _placed_caption(
        box,
        label,
        vlp,
        (_style_value(style, "labelPosition") or "center").strip().lower(),
        (_style_value(style, "align") or "center").strip().lower(),
        _num(style, "spacingTop"),
        _num(style, "spacingBottom"),
        label_band,
        text_only,
    )


def _placed_caption(
    box: Box,
    label: str,
    vlp: str,
    pos: str,
    align: str,
    spacing_top: float,
    spacing_bottom: float,
    label_band: float,
    text_only: bool,
) -> Box:
    """The caption rectangle for already-parsed label tokens (shared by
    :func:`caption_box` and :func:`side_caption_box`)."""
    lines = caption_lines(label)
    longest = max((len(ln) for ln in lines), default=0)
    text_w = longest * _tm.char_w(box.font_px)
    h = caption_band(label, label_band, box.font_px)
    w = text_w if text_only else max(box.w, text_w)
    if pos == "left":
        x = box.x - w
    elif pos == "right":
        x = box.right
    elif align == "left" and w > box.w:
        x = box.x
    elif align == "right" and w > box.w:
        x = box.right - w
    else:
        x = box.x + box.w / 2.0 - w / 2.0
    if vlp == "top":
        y = box.y - h - spacing_bottom
    elif vlp == "middle":
        y = box.y + (box.h - h) / 2.0
    else:
        y = box.bottom + spacing_top
    return Box(box.id, x, y, w, h, box.font_px)


#: Caption sides a node may declare (``Node.label_side``, 1.23.0); ``bottom`` is
#: the default and emits no extra style token.
LABEL_SIDES = ("bottom", "top", "right", "left")

_SIDE_TOKENS = {
    "top": (("verticalLabelPosition", "top"), ("verticalAlign", "bottom")),
    "right": (
        ("labelPosition", "right"),
        ("verticalLabelPosition", "middle"),
        ("align", "left"),
        ("verticalAlign", "middle"),
    ),
    "left": (
        ("labelPosition", "left"),
        ("verticalLabelPosition", "middle"),
        ("align", "right"),
        ("verticalAlign", "middle"),
    ),
}


def label_side_style(style: str, side: str) -> str:
    """``style`` with the label-position tokens of ``side`` written last.

    ``bottom`` returns ``style`` unchanged. Any existing label-position key is
    removed first, so the result carries each key once (the parsers read the
    first occurrence, draw.io the last) and re-applying is idempotent."""
    if side == "bottom":
        return style
    if side not in _SIDE_TOKENS:
        raise ValueError(f"label_side must be one of {LABEL_SIDES}, got {side!r}")
    drop = {k for k, _ in _SIDE_TOKENS[side]} | {"labelPosition", "verticalLabelPosition"}
    keep = [t for t in style.split(";") if t and t.split("=", 1)[0] not in drop]
    keep.extend(f"{k}={v}" for k, v in _SIDE_TOKENS[side])
    return ";".join(keep) + (";" if style.endswith(";") else "")


def label_side_of_style(style: str | None) -> str:
    """The caption side a node style declares: ``top`` / ``right`` / ``left``,
    else ``bottom`` (including a style with no label token)."""
    pos = (_style_value(style or "", "labelPosition") or "center").strip().lower()
    if pos in ("left", "right"):
        return pos
    if (_style_value(style or "", "verticalLabelPosition") or "").strip().lower() == "top":
        return "top"
    return "bottom"


def side_caption_box(
    box: Box, label: str, side: str, label_band: float = LABEL_BAND, *, text_only: bool = False
) -> Box:
    """The caption rectangle of an icon ``box`` whose caption is on ``side``
    (the box :func:`caption_box` reads back from the style
    :func:`label_side_style` writes)."""
    if side in ("bottom", "auto"):  # ``auto`` is unresolved: sized as the default
        return node_caption_box(box, label, label_band)
    toks = dict(_SIDE_TOKENS[side])
    return _placed_caption(
        box,
        label,
        toks["verticalLabelPosition"],
        toks.get("labelPosition", "center"),
        toks.get("align", "center"),
        0.0,
        0.0,
        label_band,
        text_only,
    )


def caption_band(label: str, label_band: float = LABEL_BAND, font_px: float = 12.0) -> float:
    """Height of a node's caption band: ``label_band`` for a one-line caption,
    plus :data:`CAPTION_LINE_H` for every further line (1.10.12 WS2: a caption
    wrapped onto two lines is measured at its real footprint everywhere).
    ``label_band <= 0`` (the legacy icon-only tests) stays as given."""
    if label_band <= 0:
        return label_band
    return _tm.scaled(label_band, font_px) + _tm.scaled(CAPTION_LINE_H, font_px) * max(
        0, len(caption_lines(label)) - 1
    )


def node_footprint(geo: DiagramGeometry, nid: str, label_band: float = LABEL_BAND) -> Box:
    """``nid``'s icon box grown downward by its real caption band
    (:func:`caption_band` of its parsed label)."""
    box = geo.nodes[nid]
    side = label_side_of_style(geo.node_styles.get(nid, "")) if geo.node_styles else "bottom"
    if side != "bottom":
        return union_with_caption(
            box, side_caption_box(box, geo.node_labels.get(nid, ""), side, label_band)
        )
    return box.footprint(caption_band(geo.node_labels.get(nid, ""), label_band, box.font_px))


def union_with_caption(box: Box, cap: Box) -> Box:
    """The bounding box of an icon ``box`` and its caption ``cap`` (the
    footprint of a node whose caption is not below it)."""
    x0, y0 = min(box.x, cap.x), min(box.y, cap.y)
    x1, y1 = max(box.right, cap.right), max(box.bottom, cap.bottom)
    return Box(box.id, x0, y0, x1 - x0, y1 - y0, box.font_px)


def wrap_caption(label: str) -> str | None:
    """The one-line caption ``label`` wrapped onto two lines, or None.

    1.10.12 WS2: an overloaded source (three right exits plus an unavoidable
    bottom exit) whose caption is wider than its icon has no bottom position
    outside the text; wrapping the caption opens one. The break is at a space
    (dropped) or after a hyphen (kept on the first line), never inside a word,
    and as close to the middle as possible: the most balanced pair of lines,
    then the earlier break. None when the label is empty, already multi-line,
    or has no break point."""
    lines = caption_lines(label)
    if len(lines) != 1:
        return None
    text = lines[0]
    best = None
    for i, ch in enumerate(text):
        if ch == " ":
            a, b = text[:i].rstrip(), text[i + 1 :].lstrip()
        elif ch == "-" and 0 < i < len(text) - 1:
            a, b = text[: i + 1], text[i + 1 :]
        else:
            continue
        if not a or not b or a.endswith(" ") or b.startswith("-"):
            continue
        key = (abs(len(a) - len(b)), max(len(a), len(b)), i)
        if best is None or key < best[0]:
            best = (key, f"{a}\n{b}")
    return best[1] if best else None


#: The label band a BOUNDARY container draws INSIDE its top edge. Unlike a node
#: (caption below the icon), a container renders its name inside the top-left of
#: the group box (``verticalAlign=top;align=left``), so the strip that a routed
#: edge must clear runs from the container's TOP edge DOWN by one text line
#: (~30px = the same one-line floor as ``LABEL_BAND``).
CONTAINER_LABEL_BAND = 30


#: Left inset assumed for a container caption whose style is unknown (kept as a
#: name for ``layout.place``; the value lives in :mod:`rule_engine.text_metrics`).
_CONTAINER_LABEL_INSET = _tm.UNKNOWN_STYLE_CAPTION_INSET


def _container_caption_width(label: str, style: str | None) -> float:
    """The caption's horizontal extent from the box's left edge, NOT capped.

    1.13.0 (review §2.2): one estimator for every container-caption check
    (:func:`rule_engine.text_metrics.container_caption_extent` — the style's
    ``spacingLeft`` + ``2 x spacing`` + longest line x 7.0px). Before 1.13.0 this
    used its own 7.5px/char and a fixed 40px inset and was capped at the box
    width, so a caption running past its border (SEP 01, ``spacingLeft=110``,
    +115px) was invisible to ``edge-crosses-container-label``. A multi-line
    caption (``<br>``, 1.13.0 L5) is sized from its LONGEST line."""
    return _tm.container_caption_extent(label, style)


#: Deprecated alias of :data:`rule_engine.text_metrics.CAPTION_CHAR_W` (1.13.0).
_CAPTION_TEXT_CHAR_W = _tm.CAPTION_CHAR_W


#: Deprecated alias of :data:`rule_engine.text_metrics.DRAWIO_LABEL_SPACING`.
_DRAWIO_LABEL_SPACING = _tm.DRAWIO_LABEL_SPACING


#: Clearance an edge keeps from either end of the caption text.
_CAPTION_CLEARANCE = 4.0


def _style_value(style: str, key: str) -> str | None:
    m = re.search(rf"(?:^|;){re.escape(key)}=([^;]*)", style or "")
    return m.group(1) if m else None


class RotatedCaptionBox(Box):
    """A container caption drawn rotated (``horizontal=0``): a narrow vertical
    strip along the left edge, not a band under the top edge."""


def caption_placement(style: str | None) -> str:
    """Where a container's caption sits: ``"top"`` (draw.io default),
    ``"bottom"`` (``verticalAlign=bottom``), ``"middle"``
    (``verticalAlign=middle``, 1.23.0) or ``"rotated"`` (``horizontal=0``).

    The side of a rotated caption is :func:`rotated_caption_side`.
    """
    if not style:
        return "top"
    if (_style_value(style, "horizontal") or "1").strip() == "0":
        return "rotated"
    va = (_style_value(style, "verticalAlign") or "top").strip().lower()
    if va in ("bottom", "middle"):
        return va
    return "top"


def rotated_caption_side(style: str | None) -> str:
    """``"left"`` or ``"right"``: the edge a ``horizontal=0`` caption runs along.

    draw.io puts a rotated label at the left edge for ``verticalAlign=top``
    (the default) and at the right edge for ``verticalAlign=bottom``."""
    va = (_style_value(style or "", "verticalAlign") or "top").strip().lower()
    return "right" if va == "bottom" else "left"


def caption_text_extent(label: str, style: str, box: Box) -> tuple[float, float]:
    """Return the ``(x0, x1)`` model-x extent of a container caption's TEXT.

    Reads the caption's real ``align`` (draw.io default ``center``),
    ``spacingLeft`` / ``spacingRight`` and ``spacing`` from its style, so a
    left-aligned OCI/AWS caption and a centred Azure/GCP caption are both located
    where draw.io actually draws them. Capped to the container's own width.

    A multi-line caption (``<br>`` splits, 1.13.0 L5) is as wide as its LONGEST
    rendered line, so a wrapped caption reports its true shorter horizontal
    extent — which is exactly what lets a vertical leg that cut the one-line
    text clear the wrapped one.
    """
    lines = caption_lines(label) or [""]
    longest = max(len(ln) for ln in lines)
    text_w = min(box.w, longest * _tm.char_w(_tm.font_px_of(style)))
    spacing = float(_style_value(style, "spacing") or _DRAWIO_LABEL_SPACING)
    sl = float(_style_value(style, "spacingLeft") or 0.0) + spacing
    sr = float(_style_value(style, "spacingRight") or 0.0) + spacing
    align = (_style_value(style, "align") or "center").lower()
    if align == "left":
        x0 = box.x + sl
    elif align == "right":
        x0 = box.x + box.w - sr - text_w
    else:
        inner_mid = box.x + sl + (box.w - sl - sr) / 2.0
        x0 = inner_mid - text_w / 2.0
    return x0, x0 + text_w


def vertical_caption_cuts(
    polylines: Sequence[Sequence[tuple[float, float]]],
    box: Box,
    band: float = CONTAINER_LABEL_BAND,
) -> list[float]:
    """Return the x of every VERTICAL leg that passes through ``box``'s caption
    strip ``[box.y, box.y + band]`` — the candidates that can cut its text."""
    xs: list[float] = []
    y0, y1 = box.y, box.y + band
    for pl in polylines:
        for p, q in zip(pl, pl[1:], strict=False):
            if abs(q[0] - p[0]) > 0.5:
                continue  # not a vertical leg
            lo, hi = min(p[1], q[1]), max(p[1], q[1])
            if hi <= y0 or lo >= y1:
                continue
            if box.x < p[0] < box.x + box.w:
                xs.append(p[0])
    return xs


def free_caption_x0(label: str, style: str, box: Box, cut_xs: Sequence[float]) -> float | None:
    """Return a caption text start ``x0`` that no ``cut_xs`` leg passes through.

    ``None`` when the caption's current position is already clear. Otherwise the
    nearest clear start to the current one, searched on the grid, rightward for a
    left-aligned caption (it stays left-anchored) and both ways for a centred
    one. Falls back to ``None`` when no clear slot fits inside the box.
    """
    x0, x1 = caption_text_extent(label, style, box)
    text_w = x1 - x0

    def clear(a: float) -> bool:
        return all(
            not (a - _CAPTION_CLEARANCE < cx < a + text_w + _CAPTION_CLEARANCE) for cx in cut_xs
        )

    if clear(x0):
        return None
    lo = box.x + _DRAWIO_LABEL_SPACING + GRID
    hi = box.x + box.w - GRID - text_w
    align = (_style_value(style, "align") or "center").lower()
    steps = range(1, int(box.w // GRID) + 1)
    for k in steps:
        for cand in (x0 + k * GRID,) if align == "left" else (x0 + k * GRID, x0 - k * GRID):
            if lo <= cand <= hi and clear(cand):
                return cand
    return None


def container_caption_geom(
    label: str,
    style: str | None,
    c: Box,
    band: float = CONTAINER_LABEL_BAND,
    solver: bool = False,
) -> tuple[Box, tuple[float, float] | None]:
    """The caption geometry :func:`check_edge_crosses_container_label` judges:
    the caption band box (left-aligned, as wide as the caption text) and, when
    the real style is known, the text's x extent. Precomputable per container."""
    # The caption is left-aligned: size its width from the real caption text
    # so a corridor RIGHT of the (short) text does not false-flag, while a run
    # slicing a LONG caption still trips.
    # 1.13.0: ``solver=True`` (the scored objective, :func:`rule_violations`)
    # keeps the frozen pre-1.13.0 band model; lint and the finishing passes use
    # the unified, uncapped :func:`_container_caption_width`.
    label_w = (
        _tm.solver_container_caption_extent(label, c.w)
        if solver
        else _container_caption_width(label, style)
    )
    # A wrapped caption (``<br>``, 1.13.0 L5) occupies one further line-height
    # per extra line, so a horizontal run along line 2 is still judged.
    n_lines = max(1, len(caption_lines(label)))
    font = _tm.font_px_of(style)
    band_h = _tm.scaled(band, font) + _tm.scaled(CAPTION_LINE_H, font) * (n_lines - 1)
    placement = caption_placement(style)
    if placement == "rotated":
        # The text runs up the left edge: a strip ``band`` wide, as long as the
        # caption text, centred on the box (``align`` is along the strip).
        text_len = min(c.h, label_w)
        rx = c.right - band_h if rotated_caption_side(style) == "right" else c.x
        return RotatedCaptionBox(c.id, rx, c.y + (c.h - text_len) / 2.0, band_h, text_len), None
    if placement == "bottom":
        # Bottom-aligned caption: the band hangs from the container's bottom edge.
        box = Box(c.id, c.x, c.bottom - band_h, label_w, band_h)
        extent = caption_text_extent(label, style, c) if style is not None else None
        return box, extent
    if placement == "middle":
        # Vertically centred caption (``verticalAlign=middle``): a band across
        # the middle of the box (1.23.0, FB-28).
        box = Box(c.id, c.x, c.y + (c.h - band_h) / 2.0, label_w, band_h)
        extent = caption_text_extent(label, style, c) if style is not None else None
        return box, extent
    box = Box(c.id, c.x, c.y, label_w, band_h)  # top-left .. +N lines
    extent = caption_text_extent(label, style, c) if style is not None else None
    return box, extent


def polyline_cuts_container_caption(
    polyline: Sequence[Point],
    c: Box,
    caption: tuple[Box, tuple[float, float] | None],
    band: float = CONTAINER_LABEL_BAND,
) -> bool:
    """Whether ``polyline`` cuts container ``c``'s caption (see
    :func:`check_edge_crosses_container_label` for the two conditions)."""
    label, extent = caption
    if isinstance(label, RotatedCaptionBox):
        # A rotated caption is a vertical strip: a VERTICAL leg laid along it
        # (or a horizontal one running across it) cuts the text.
        for p, q in zip(polyline, polyline[1:], strict=False):
            if abs(q[0] - p[0]) <= abs(q[1] - p[1]):
                seg_x = (p[0] + q[0]) / 2.0
                if label.x <= seg_x <= label.right:
                    if (
                        min(max(p[1], q[1]), label.bottom) - max(min(p[1], q[1]), label.y)
                        > 2 * GRID
                    ):
                        return True
            else:
                seg_y = (p[1] + q[1]) / 2.0
                if label.y <= seg_y <= label.bottom:
                    if min(max(p[0], q[0]), label.right) - max(min(p[0], q[0]), label.x) > 2 * GRID:
                        return True
        return False
    # A run only defects the caption when a HORIZONTAL segment runs along it.
    # A near-VERTICAL segment that crosses the band is an edge dropping IN
    # through the container's top edge to reach a target inside it (the
    # sanctioned top entry) — not a run along the caption — so it is not
    # flagged. The discriminator is the segment's direction, not which
    # container the endpoints belong to. A run defects the caption only when a
    # HORIZONTAL segment travels ALONG it for a meaningful distance — its
    # overlap with the caption band's x-extent exceeds a short-step threshold:
    # a short final entry-approach step that only grazes the caption's right
    # edge (l4/l9 clipping ~7px) is below it; a long run laid along the
    # caption (edge 2, or a cross-region rep line at the caption's y — l11)
    # exceeds it.
    lab_x0, lab_x1 = label.x, label.right
    lab_y0, lab_y1 = label.y, label.bottom
    for p, q in zip(polyline, polyline[1:], strict=False):
        if abs(q[0] - p[0]) <= abs(q[1] - p[1]):
            continue  # not a horizontal segment
        seg_y = (p[1] + q[1]) / 2.0
        if not (lab_y0 <= seg_y <= lab_y1):
            continue  # not within the caption's vertical band
        seg_lo, seg_hi = min(p[0], q[0]), max(p[0], q[0])
        if min(seg_hi, lab_x1) - max(seg_lo, lab_x0) > 2 * GRID:
            return True
    # 1.10.3: a VERTICAL leg through the caption TEXT cuts it too. The
    # sanctioned top entry drops through the container's top edge, but it must
    # do so beside the caption, not through its letters (edges 1/15 slicing the
    # left-aligned ``vpc-primary …`` caption on the OCI landscape). Needs the
    # real style to locate the text, so it applies only to a parsed diagram.
    if extent is not None:
        tx0, tx1 = extent
        # A bottom / middle caption's strip is at the label's own y, not the top.
        strip = c if label.y == c.y else Box(c.id, c.x, label.y, c.w, label.h)
        return any(
            tx0 - _CAPTION_CLEARANCE < cx < tx1 + _CAPTION_CLEARANCE
            for cx in vertical_caption_cuts([polyline], strip, label.h if label.y != c.y else band)
        )
    return False


def check_edge_crosses_container_label(
    geo: DiagramGeometry,
    band: float = CONTAINER_LABEL_BAND,
    solver: bool = False,
) -> list[tuple[str, str]]:
    """Return ``(edge_id, container_id)`` for edges whose polyline cuts a
    **container's top label band** — the caption strip a Boundary / Network
    Boundary group draws inside its top edge (``verticalAlign=top``).

    A cross-region corridor placed one grid step above a target VPC can run
    straight along that VPC's top edge, slicing its ``vpc-...`` caption (the
    edge-2 → ``vpc-passive`` defect) — a crossing the node-label check
    (:func:`check_edge_crosses_label`, which measures node captions only) never
    sees. This samples each edge's full polyline against every container's top
    band with the same :func:`segment_crosses_box` predicate.

    An edge legitimately entering or leaving a container touches its border, so a
    container is skipped for an edge whose source **or** target sits inside that
    container's box — only an *unrelated* container's caption is a defect.
    Advisory (WARNING), like ``edge-crosses-label``."""
    out: list[tuple[str, str]] = []
    nodes = geo.nodes
    for e in geo.edges:
        if e.source not in nodes or e.target not in nodes:
            continue
        s, t = nodes[e.source], nodes[e.target]
        ex = e.exit[0] if e.exit[0] is not None else 1.0
        ey = e.exit[1] if e.exit[1] is not None else 0.5
        nx = e.entry[0] if e.entry[0] is not None else 0.0
        ny = e.entry[1] if e.entry[1] is not None else 0.5
        polyline = [(s.x + ex * s.w, s.y + ey * s.h)]
        polyline += list(e.points)
        polyline += [(t.x + nx * t.w, t.y + ny * t.h)]
        for cid, c in geo.containers.items():
            caption = container_caption_geom(
                geo.container_labels.get(cid, ""),
                geo.container_styles.get(cid),
                c,
                band,
                solver=solver,
            )
            crossed = polyline_cuts_container_caption(polyline, c, caption, band)
            if crossed:
                out.append((e.id, cid))
        # 1.13.0: a decorative group's caption strip is an obstacle too.
        # 1.13.0 phase 3 (item 6, F1): the old rule exempted ANY edge with an
        # endpoint inside the group, so a member edge that RAN ALONG the group
        # caption (06 e8 lti→Atlas, 07 e7 through "Async") linted clean. Now the
        # exemption is scoped to the member's own **final approach leg** — the
        # one segment incident to the in-group endpoint, which must cross the
        # caption band to reach its member. The rest of a member edge's polyline
        # is judged like any other route, so a long run along the caption is
        # flagged (reason ``group:<id>``).
        for gid, gb in geo.group_boxes.items():
            s_in = _box_inside(s, gb)
            t_in = _box_inside(t, gb)
            gband = group_caption_band(gid)
            caption = container_caption_geom(
                geo.group_labels.get(gid, ""), geo.group_styles.get(gid), gb, gband
            )
            if not (s_in or t_in):
                tested = polyline
            else:
                # Drop the approach leg incident to the in-group endpoint: the
                # first leg when the source is inside, the last leg when the
                # target is inside (both when both are, a wholly-internal edge).
                tested = list(polyline)
                if t_in and len(tested) >= 2:
                    tested = tested[:-1]
                if s_in and len(tested) >= 2:
                    tested = tested[1:]
                if len(tested) < 2:
                    continue
            if polyline_cuts_container_caption(tested, gb, caption, gband):
                out.append((e.id, f"group:{gid}"))
    return sorted(set(out))


#: Caption strip a decorative group box reserves inside its top edge (1.13.0):
#: ``diagram_layout._FLOW_GROUP_CAPTION`` (22) / ``_BAND_GROUP_CAPTION`` (28).
FLOW_GROUP_CAPTION_BAND = 22.0


BAND_GROUP_CAPTION_BAND = 28.0


def group_caption_band(group_id: str) -> float:
    """The caption-strip height of a ``flowgroup-*`` / ``bandgroup-*`` box."""
    return BAND_GROUP_CAPTION_BAND if group_id.startswith("bandgroup-") else FLOW_GROUP_CAPTION_BAND
