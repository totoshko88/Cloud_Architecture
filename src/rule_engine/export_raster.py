#!/usr/bin/env python3
"""Export a .drawio to a .drawio.png within the D7 budget, embedding local icons.

``--format svg`` is an opt-in vector export (``<name>.drawio.svg``) through the same
draw.io CLI: no pixel/byte budget (those are raster limits), not part of the artifact
triple or the raster gate, byte-stable via :func:`normalise_svg`.

Why this exists
---------------
The committed golden-example ``.drawio`` sources reference provider icons by a
**repo-relative file path** for the image-shape providers (GCP category icons
under ``assets/vendor/...``). draw.io *desktop* renders those fine, and keeping
a file path (not a base64 ``data:`` URI) in the committed source is required by
the linter — ``image=data:image/svg...`` trips the ``icon-resolved`` rule.

But the **headless draw.io CLI** refuses to load local files during export
(Electron: ``Blocked loading file from file://...``), so every ``assets/vendor``
file-path icon renders as the default placeholder glyph in the exported PNG.
(AWS uses built-in ``mxgraph.aws4.*`` stencils and OCI embeds its stencils, so
neither is affected; Azure uses draw.io-internal ``img/lib/azure2`` shapes that
ship inside draw.io itself, so it renders too. Only the GCP ``assets/vendor``
file paths are blocked.)

This script bridges that gap deterministically: it reads the source, rewrites
each ``image=<repo-relative asset path>`` into an inlined
``image=data:image/svg+xml,<base64>`` in a **temporary copy only**, and runs the
draw.io CLI on that copy to produce the final ``.drawio.png``. The committed
source keeps its lint-clean file paths; the exported raster shows the real
icons. Only ``assets/vendor/...`` paths are inlined — ``data:`` URIs,
draw.io-internal ``img/lib`` references, and URLs are left untouched.

Usage::

    rule-engine-export-raster examples/gcp/01-gcp-vertex-pipeline.drawio
    rule-engine-export-raster --all          # every examples/**/*.drawio

This is the packaged form of the exporter (console script
``rule-engine-export-raster``); ``scripts/export_raster.py`` is a thin shim
that calls :func:`main` here, so both entry points share one implementation.

Requires the ``drawio`` CLI on PATH (draw.io desktop).

Export scale (1.10.12 decision 1)
---------------------------------
The exporter parses the page, measures the natural canvas width ``W`` (the
rendered extent of every vertex, captions included) and exports at
``--scale = min(cap, (max_width - 2*border) / W)`` with ``max_width`` the class
budget (1600 flow / 3600 landscape) and ``cap`` the upscale ceiling — ``1.5`` by
default, raised to ``2.5`` for a very small flow canvas (``W <=`` 1000px, 1.11.0
E-04) so a tiny single-path diagram is not left a postage stamp. A canvas that
fits its budget is never downscaled (the fit term is ≥ 1); a canvas over its
budget is fitted down automatically, flow and landscape alike. The budget fit
term always binds, so even at the raised cap a small flow stays within the
1600px/500KB flow budget. Only when even the 0.5 legibility floor cannot fit
(``fit < MIN_EXPORT_SCALE``) does the export **fail** with a "split the diagram"
error and write no PNG.

Hygiene (R8.5)
--------------
* ``subprocess.run`` is called with ``timeout=180`` so a hung draw.io CLI is
  killed rather than hanging the whole run forever; a ``TimeoutExpired`` is a
  failure, never a silent OK.
* The inlined temp copy is written to ``.build-tools/export-tmp`` (repo-local,
  so a snap/AppArmor-confined draw.io CLI can still read it — it cannot read
  ``/tmp`` — but **outside** ``examples/``) and removed in a ``finally`` block.
* A referenced ``assets/vendor`` asset that does not exist is a failure: the
  exporter raises listing the missing paths instead of exporting a broken image
  and reporting "OK".
"""

from __future__ import annotations

import argparse
import base64
import glob
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from rule_engine.engine_assets import asset_root, locate_asset, sniff_mime

# The asset root defaults to the CURRENT WORKING DIRECTORY (the workspace a
# user runs the exporter in), NOT a repo path — the packaged console script
# has no repo checkout. ``image=assets/vendor/...`` tokens are resolved under
# this root; ``--repo-root`` / the ``repo_root`` argument override it. The
# ``RULE_ENGINE_ASSET_ROOT`` environment variable sets it without a chdir
# (1.19.0, FB-13). ``ASSET_ROOT`` is resolved on access (PEP 562), not at import.


def __getattr__(name: str) -> Path:
    if name == "ASSET_ROOT":
        return asset_root()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# image=<path> where <path> is a workspace-relative asset file we must inline.
_ASSET_IMAGE_RE = re.compile(r"image=(assets/vendor/[^;\"]+)")

# Class-aware export budgets (match the raster gate's class-aware budget in
# rule_engine.raster_gate). A ``flow`` diagram fits a doc column at 1600px; a
# ``landscape`` as-built may run to 3600px. The class is read from the
# companion .diagram.md.
FLOW_MAX_WIDTH = 1600
LANDSCAPE_MAX_WIDTH = 3600

#: 1.13.0 (regional-band): class-aware HEIGHT budgets, mirroring the raster
#: gate's height budget (``raster_gate.MAX_HEIGHT_PX`` /
#: ``LANDSCAPE_MAX_HEIGHT_PX``). The default export now fits the canvas to the
#: SMALLER of the width and height budget scales, so a tall-but-narrow landscape
#: auto-fits the height budget without a manual ``--max-width`` (engine feedback
#: IHTC revision d, item 3). ``--max-width`` remains an explicit override that
#: only constrains the width.
FLOW_MAX_HEIGHT = 1600
LANDSCAPE_MAX_HEIGHT = 3600

#: Upper export scale (1.10.12 decision 1). Before 1.10.12 every raster was
#: upscaled toward a class TARGET width (1600 flow / 3400 landscape), so a
#: 1360px landscape exported at ~2.5x and the PNG said nothing about how the
#: canvas was used (defect C11). The scale is now ``min(1.5, fit)``: crisp on a
#: HiDPI screen, never inflated to fill the budget.
MAX_EXPORT_SCALE = 1.5

#: 1.11.0 ITEM D (E-04): a VERY SMALL flow canvas gets a higher upscale cap so a
#: tiny single-path diagram (a two/three-node context view) is not left a
#: postage stamp. A flow whose natural width ``W`` is at or below
#: :data:`FLOW_SMALL_WIDTH` may upscale up to :data:`FLOW_SMALL_MAX_SCALE`
#: instead of the default :data:`MAX_EXPORT_SCALE`. This touches ONLY the scale
#: ceiling in :func:`compute_scale`; the ``_canvas_width`` width model and the
#: G35 ``_WRAPPED_TEXT_RENDER_OVERSHOOT`` correction are untouched, and the
#: budget fit term ``(budget - 2*border) / W`` still binds, so a small flow
#: never exceeds the 1600px / 500KB flow budget. Landscapes and any flow wider
#: than :data:`FLOW_SMALL_WIDTH` keep the 1.5 cap, so every shipped golden whose
#: canvas is wider than 1000px is byte-identical.
FLOW_SMALL_WIDTH = 1000
FLOW_SMALL_MAX_SCALE = 2.5

EXPORT_BORDER = "8"
EXPORT_THEME = "light"

#: The draw.io CLI renders a WRAPPED text box (``whiteSpace=wrap`` — the Flow /
#: Legend furniture) ~15px past its box border. ``_canvas_width`` adds this to a
#: wrapped box's right edge so the natural width reflects the real render, not
#: the box width (Theme 13 opt1). Measured from the 06-flow legend-bounded
#: overshoot; applied uniformly, it adds 15px to every corpus width (the
#: Flow/Legend box is the right-most element in all 15), which is the intentional
#: corpus re-render accompanying this fix.
_WRAPPED_TEXT_RENDER_OVERSHOOT = 15.0

#: Legibility floor for the over-budget fit-down (Theme 23, extended to flows in
#: 1.10.12): a canvas wider than its class budget is scaled down to fit, but
#: never below this factor — below it the icons are too small to read, and the
#: right answer is to split or page the diagram rather than export an illegible
#: postage stamp.
MIN_EXPORT_SCALE = 0.5

#: 1.11.0 WS2: A4 soft-target width in px at 96dpi (landscape A4 ≈ 1123px; the
#: portrait 794px is too narrow for any real diagram). Used ONLY when a caller
#: opts in with ``--paper a4``: it is a SOFT ceiling that pulls a small canvas
#: down toward an A4-printable width, but the raster budget and the legibility
#: floor always win — A4 never inflates a canvas, never pushes the scale below
#: ``MIN_EXPORT_SCALE``, and never overrides an over-budget fit. Off by default,
#: so every existing export is byte-identical.
A4_TARGET_WIDTH = 1123
#: Back-compat alias (pre-1.10.12 name; the floor applied to landscapes only).
LANDSCAPE_MIN_SCALE = MIN_EXPORT_SCALE

#: Seconds before a hung draw.io CLI export is killed (R8.5).
EXPORT_TIMEOUT = 180

#: Sub-path (under the asset root) for inlined temp copies — repo-local so a
#: snap/AppArmor-confined draw.io CLI can read it (it cannot read /tmp), yet
#: OUTSIDE examples/ (R8.5).
EXPORT_TMP_SUBDIR = ".build-tools/export-tmp"


class MissingAssetError(RuntimeError):
    """Raised when a source references ``assets/vendor`` files that do not exist.

    Rather than silently leaving the broken ``image=<path>`` in place and
    exporting a placeholder glyph (then reporting "OK"), the exporter fails and
    names every missing asset (R8.5)."""

    def __init__(self, source: Path, missing: Sequence[str]) -> None:
        self.source = source
        self.missing = list(missing)
        listed = ", ".join(self.missing)
        super().__init__(f"{source}: missing referenced asset(s): {listed}")


class CanvasTooWideError(RuntimeError):
    """Raised when a diagram cannot fit its class budget even at the 0.5 floor.

    This is the "split the diagram" signal: the exporter refuses to shrink a
    canvas below :data:`MIN_EXPORT_SCALE`, and writes no PNG."""

    def __init__(self, source: Path, width: float, diagram_class: str, max_width: int) -> None:
        self.source = source
        self.width = width
        self.diagram_class = diagram_class
        self.max_width = max_width
        super().__init__(
            f"{source}: canvas {int(round(width))}px exceeds the "
            f"{diagram_class} budget even at scale {MIN_EXPORT_SCALE} — "
            "split the diagram"
        )


def _diagram_class_of(source: Path) -> str:
    """Return ``diagram_class`` from the .drawio's companion doc (default flow)."""
    companion = (
        Path(str(source)[: -len(".drawio")] + ".diagram.md")
        if str(source).endswith(".drawio")
        else None
    )
    if companion is None or not companion.is_file():
        return "flow"
    try:
        text = companion.read_text(encoding="utf-8")
    except OSError:
        return "flow"
    m = re.search(r"^diagram_class:\s*([A-Za-z_]+)\s*$", text, re.MULTILINE)
    return m.group(1).strip().lower() if m else "flow"


def _diagram_background_of(source: Path) -> str:
    """Return ``raster_background`` from the .drawio's companion doc (default white).

    Any value other than ``transparent`` falls back to ``"white"`` (the safe
    default), matching the raster gate's :func:`raster_gate._diagram_background_of`
    so the exporter and the checker never disagree on the mode (Requirement 4,
    item D)."""
    companion = (
        Path(str(source)[: -len(".drawio")] + ".diagram.md")
        if str(source).endswith(".drawio")
        else None
    )
    if companion is None or not companion.is_file():
        return "white"
    try:
        text = companion.read_text(encoding="utf-8")
    except OSError:
        return "white"
    m = re.search(
        r"""^raster_background:\s*['"]?([A-Za-z_]+)['"]?\s*(?:\#.*)?$""", text, re.MULTILINE
    )
    if not m:
        return "white"
    return "transparent" if m.group(1).strip().lower() == "transparent" else "white"


def _mime_for(path: Path, data: bytes | None = None) -> str:
    """The image MIME of an asset: sniffed from its bytes, else its suffix.

    1.10.12: a PNG saved under an ``.svg`` name (or any mislabelled file) is
    inlined with its real MIME — draw.io renders a wrong MIME as a broken image.
    """
    if data is None:
        try:
            data = path.read_bytes()
        except OSError:
            data = b""
    return sniff_mime(data, path.name)


def missing_assets(text: str, repo_root: Path | None = None) -> list[str]:
    """Return the ``assets/vendor`` paths referenced by ``text`` that do not exist.

    Every ``image=assets/vendor/...`` token whose target file is absent under
    ``repo_root`` is collected (de-duplicated, in first-seen order). An empty
    list means every referenced asset resolves."""
    seen: list[str] = []
    for match in _ASSET_IMAGE_RE.finditer(text):
        rel = match.group(1)
        if rel in seen:
            continue
        if locate_asset(rel, repo_root) is None:
            seen.append(rel)
    return seen


def inline_local_images(text: str, repo_root: Path | None = None) -> str:
    """Rewrite every ``image=assets/vendor/...`` token to an inlined data URI.

    Non-asset image styles (draw.io ``img/lib`` internals, ``data:`` URIs, and
    URLs) do not match ``_ASSET_IMAGE_RE`` and are left unchanged. A referenced
    file that does not exist is left as-is here; callers detect that with
    :func:`missing_assets` and fail before export (R8.5), rather than silently
    dropping the icon.
    """

    def repl(match: re.Match) -> str:
        rel = match.group(1)
        asset = locate_asset(rel, repo_root)
        if asset is None:
            return match.group(0)
        raw = asset.read_bytes()
        data = base64.b64encode(raw).decode("ascii")
        return f"image=data:{_mime_for(asset, raw)},{data}"

    return _ASSET_IMAGE_RE.sub(repl, text)


def _canvas_width(source: Path) -> float:
    """Return the natural canvas width ``W`` of ``source``: the rightmost
    rendered extent, plus any extent that overflows LEFT of ``x = 0``.

    draw.io crops the export to the bounding box of everything it draws, and a
    node's caption is part of that box. Each vertex's horizontal extent is
    therefore estimated from what it renders (1.10.7, M5):

    * a cell with ``verticalLabelPosition=bottom`` and a non-empty label spans
      its centre ± ``max(w, longest_line × 7.0) / 2`` — the caption may be wider
      than the icon (``geometry.node_caption_box``'s estimator);
    * a ``text;`` cell without ``whiteSpace=wrap`` spans
      ``x .. max(x + w, x + longest_line × 7.0 × fontSize / 12)`` — unwrapped text
      runs past its box;
    * any other vertex spans ``x .. x + w``.

    ``W = max_right − min(0, min_left)``. Before 1.10.7 only the vertex boxes'
    right edge was measured, so a wide caption on a node at the left margin
    (the quick summary: caption from x = −22) grew the real export past the
    computed width and the PNG came out 1610px — over the 1600px flow budget.
    Parsed with :mod:`rule_engine.drawio_model` so this matches the geometry the
    linter and layout engine use. A page with no vertices yields 0.0.
    """
    from rule_engine.drawio_model import DrawioParseError, absolute_origin, parse_drawio
    from rule_engine.geometry import caption_lines
    from rule_engine.text_metrics import char_w, font_px_of

    try:
        pages = parse_drawio(source.read_bytes(), path=str(source))
    except DrawioParseError:
        # A source we cannot parse cannot be measured. Return 0.0 so the caller
        # exports at scale 1 (never downscaling) rather than crashing — a real
        # golden always parses; this only spares degenerate/placeholder inputs.
        return 0.0
    max_right = 0.0
    min_left = 0.0
    for page in pages:
        for cell in page.cells.values():
            if not cell.vertex or cell.geom is None:
                continue
            x, _y = absolute_origin(page, cell.id)
            w = cell.geom.w or 0.0
            left, right = x, x + w
            style = cell.style_map
            longest = max((len(ln) for ln in caption_lines(cell.label)), default=0)
            if longest and style.get("verticalLabelPosition") == "bottom":
                half = max(w, longest * char_w(font_px_of(cell.style))) / 2.0
                left, right = x + w / 2.0 - half, x + w / 2.0 + half
            elif longest and "text" in style and style.get("whiteSpace") != "wrap":
                right = max(right, x + longest * char_w(font_px_of(cell.style)))
            elif "text" in style and style.get("whiteSpace") == "wrap":
                # A WRAPPED text box (the Flow / Legend furniture) is rendered by
                # the draw.io CLI ~15px PAST its box border, so its true right
                # edge exceeds the box width (Theme 13 opt1, feedback-diagnosed
                # with hard numbers). When the Flow/Legend block is the right-most
                # element — which it always is under right-margin placement — the
                # mandatory upscale magnified that ~15px into a 12-14px flow-budget
                # overshoot the exporter could not see. Measuring the real render
                # here means the scale is computed against the true width and a
                # legend-bounded flow is correctly downscaled under budget.
                right = max(right, x + w + _WRAPPED_TEXT_RENDER_OVERSHOOT)
            max_right = max(max_right, right)
            min_left = min(min_left, left)
    return max_right - min(0.0, min_left)


def _canvas_height(source: Path) -> float:
    """Return the natural canvas height ``H`` of ``source``: the bottommost
    rendered extent minus the topmost (1.13.0, regional-band).

    draw.io crops the export to the bounding box of everything it draws. Each
    vertex contributes ``y .. y + h``; a bottom-positioned caption adds one
    ``LABEL_BAND`` below the icon (the ``verticalLabelPosition=bottom`` case),
    matching :func:`_canvas_width`'s caption-aware horizontal estimate. The
    height fit in :func:`compute_scale` uses this so a tall-but-narrow landscape
    is fitted DOWN to the height budget automatically, without a manual
    ``--max-width``. A page with no vertices yields 0.0.
    """
    from rule_engine.drawio_model import DrawioParseError, absolute_origin, parse_drawio
    from rule_engine.geometry import LABEL_BAND, caption_lines
    from rule_engine.text_metrics import font_px_of, scaled

    try:
        pages = parse_drawio(source.read_bytes(), path=str(source))
    except DrawioParseError:
        return 0.0
    max_bottom = 0.0
    min_top = 0.0
    seen = False
    for page in pages:
        for cell in page.cells.values():
            if not cell.vertex or cell.geom is None:
                continue
            ax, y = absolute_origin(page, cell.id)
            h = cell.geom.h or 0.0
            top, bottom = y, y + h
            style = cell.style_map
            lines = caption_lines(cell.label)
            longest = max((len(ln) for ln in lines), default=0)
            if longest and style.get("verticalLabelPosition") == "bottom":
                # 1.13.0 phase 3 (item 13): a bottom caption renders ONE label
                # band per wrapped line below the icon, not a single fixed band.
                # A two-line member name (SEP 12) overran the fixed estimate, so
                # the height was underestimated and the PNG came out taller than
                # the budget. One band per line matches the horizontal estimate.
                bottom = y + h + scaled(LABEL_BAND, font_px_of(cell.style)) * max(1, len(lines))
            if not seen:
                min_top = top
                seen = True
            max_bottom = max(max_bottom, bottom)
            min_top = min(min_top, top)
        # 1.13.0 phase 3 (item 13): edge waypoints and contact points extend the
        # canvas too — a return-bus lane below the lowest icon, or a top corridor
        # above it, is drawn but carried on an EDGE, not a vertex, so the
        # vertex-only estimate missed it (SEP 12). Include every absolute edge
        # point (waypoints + resolved contacts).
        for p in _edge_points(page, absolute_origin):
            if not seen:
                min_top = p
                seen = True
            max_bottom = max(max_bottom, p)
            min_top = min(min_top, p)
    return max_bottom - min_top


def _edge_points(page, absolute_origin) -> list[float]:
    """Absolute Y coordinates of every edge waypoint on ``page`` (1.13.0 item 13).

    Each edge's ``mxGeometry`` carries interior ``<mxPoint>`` waypoints (and,
    when pinned, source/target points) in PAGE coordinates — the builder emits
    absolute model coordinates — so a return-bus lane or a top corridor drawn on
    an edge is covered. Contact points that live only as exit/entry fractions on
    the attached node are already covered by that node's box."""
    ys: list[float] = []
    for cell in page.cells.values():
        if cell.vertex or cell.geom is None:
            continue
        for pt in getattr(cell.geom, "points", ()) or ():
            if pt is not None and pt[1] is not None:
                ys.append(float(pt[1]))
        src_pt = getattr(cell.geom, "source_point", None)
        tgt_pt = getattr(cell.geom, "target_point", None)
        for pt in (src_pt, tgt_pt):
            if pt is not None and pt[1] is not None:
                ys.append(float(pt[1]))
    return ys


def compute_scale(
    source: Path,
    diagram_class: str | None = None,
    max_width_override: int | None = None,
    paper: str | None = None,
) -> tuple[float, float]:
    """Return ``(scale, width)`` for exporting ``source``.

    ``width`` is the natural canvas width ``W``. ``scale`` is
    ``min(MAX_EXPORT_SCALE, (max_width - 2*border) / W)`` (1.10.12 decision 1):
    at most 1.5, never below 1 while the canvas fits its class budget, and below
    1 only for an over-budget canvas, which is fitted down automatically (no
    ``--max-width`` needed). A fit below :data:`MIN_EXPORT_SCALE` raises
    :class:`CanvasTooWideError` (the "split the diagram" signal).

    **Theme 13 — ``max_width_override``.** When a caller passes
    ``max_width_override`` (CLI ``--max-width``), that value REPLACES the class
    budget in the same formula, without the legibility floor.
    """
    dclass = diagram_class or _diagram_class_of(source)
    is_landscape = dclass == "landscape"
    max_width = LANDSCAPE_MAX_WIDTH if is_landscape else FLOW_MAX_WIDTH

    width = _canvas_width(source)
    border = int(EXPORT_BORDER) * 2

    if width <= 0:
        # Degenerate/empty canvas: nothing to scale up or down.
        return (1.0, width)

    if max_width_override is not None:
        # Opt-in (Theme 13): the override REPLACES the class budget. Same policy
        # as the default path, but with no legibility floor — the caller asked
        # for this width explicitly.
        if max_width_override <= border:
            raise CanvasTooWideError(source, width, dclass, max_width_override)
        return (min(MAX_EXPORT_SCALE, (max_width_override - border) / width), width)

    # 1.10.12 decision 1: ``scale = min(1.5, (budget - 2*border) / W)``. The fit
    # term is below 1 only when the canvas is over its class budget, so the
    # exporter never downscales a canvas that fits, and fits an over-budget one
    # (flow or landscape) down automatically instead of failing.
    fit = (max_width - border) / width
    if fit < MIN_EXPORT_SCALE:
        # Even at the legibility floor it will not fit: refuse rather than export
        # an illegible postage stamp (split or page the diagram instead).
        raise CanvasTooWideError(source, width, dclass, max_width)
    # 1.11.0 ITEM D (E-04): a very small flow canvas may upscale past the default
    # 1.5 cap (up to FLOW_SMALL_MAX_SCALE) so a tiny single-path diagram is not a
    # postage stamp. Scoped to a non-landscape canvas at or under
    # FLOW_SMALL_WIDTH; landscapes and wider flows keep the 1.5 cap, so every
    # golden wider than 1000px is byte-identical. The budget fit term still binds
    # below, so even at 2.5 a small flow cannot exceed the 1600px/500KB budget.
    cap = (
        FLOW_SMALL_MAX_SCALE
        if (not is_landscape and width <= FLOW_SMALL_WIDTH)
        else MAX_EXPORT_SCALE
    )
    scale = min(cap, fit)

    # 1.13.0 (regional-band): HEIGHT-aware fit. A tall-but-narrow canvas can fit
    # the width budget yet overshoot the class HEIGHT budget (the IHTC landscape
    # with its supporting column), which ``rule-engine-check-rasters`` then
    # blocks — previously only a manual ``--max-width`` fixed it. Fit the scale
    # down to the height budget too: ``scale = min(scale, (max_height - border)
    # / H)``. This ONLY ever REDUCES the scale, and only when the canvas would
    # otherwise exceed the height budget at the width-chosen scale, so every
    # golden that already fits its height budget is byte-identical. The floor
    # still applies (a canvas that cannot fit even at the floor is a split
    # signal). ``--max-width`` stays an explicit width-only override (above).
    max_height = LANDSCAPE_MAX_HEIGHT if is_landscape else FLOW_MAX_HEIGHT
    height = _canvas_height(source)
    if height > 0 and height * scale > (max_height - border):
        height_fit = (max_height - border) / height
        if height_fit < MIN_EXPORT_SCALE:
            raise CanvasTooWideError(source, width, dclass, max_width)
        scale = min(scale, height_fit)

    # 1.11.0 WS2: A4 soft target. When the caller opts in with ``--paper a4``,
    # pull a canvas that would otherwise upscale past an A4-printable width DOWN
    # toward A4, but never below the legibility floor and never above the budget
    # fit — the raster budget always wins. A canvas already at or under the A4
    # width keeps its budget scale (A4 never inflates). No opt-in ⇒ unchanged.
    if paper == "a4":
        a4_fit = (A4_TARGET_WIDTH - border) / width
        if a4_fit < scale:
            scale = max(MIN_EXPORT_SCALE, a4_fit)
    return (scale, width)


def export_one(
    source: str | Path,
    repo_root: Path | None = None,
    drawio: str = "drawio",
    max_width_override: int | None = None,
    paper: str | None = None,
) -> Path:
    """Export ``source`` (a .drawio) to ``source + '.png'`` with icons inlined.

    Returns the output PNG path. Raises:

    * :class:`MissingAssetError` when the source references an ``assets/vendor``
      file that does not exist (R8.5) — fail rather than export a broken image;
    * :class:`CanvasTooWideError` when the canvas cannot fit its class budget
      even at :data:`MIN_EXPORT_SCALE` — the "split the diagram" signal;
    * ``subprocess.CalledProcessError`` if the draw.io CLI exits non-zero;
    * ``subprocess.TimeoutExpired`` if the CLI hangs past ``EXPORT_TIMEOUT``;
    * ``FileNotFoundError`` if the CLI is absent.
    """
    repo_root = asset_root(repo_root)
    source = Path(source)
    out_png = Path(str(source) + ".png")
    original = source.read_text(encoding="utf-8")

    # Fail-honest on a missing referenced asset instead of exporting a broken
    # image and reporting OK (R8.5).
    missing = missing_assets(original, repo_root)
    if missing:
        raise MissingAssetError(source, missing)

    # min(1.5, fit), or refuse below the floor. Computed before touching the CLI
    # so a too-wide canvas fails without spawning draw.io or writing a temp copy.
    dclass = _diagram_class_of(source)
    scale, _width = compute_scale(source, dclass, max_width_override, paper)

    inlined = inline_local_images(original, repo_root)

    tmp_dir: str | None = None
    if inlined == original:
        # No local assets to inline (AWS/OCI/Azure): export the source directly.
        export_input = str(source)
    else:
        # Write the inlined copy under .build-tools/export-tmp (R8.5): repo-local
        # so a snap/AppArmor-confined draw.io CLI can read it (it cannot read
        # /tmp), yet OUTSIDE examples/ so no transient copy ever appears among
        # the published artifacts. Cleaned up in the finally block below.
        export_tmp_dir = repo_root / EXPORT_TMP_SUBDIR
        export_tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_dir = tempfile.mkdtemp(dir=str(export_tmp_dir))
        tmp_copy = Path(tmp_dir) / f"{source.stem}.inlined.drawio"
        tmp_copy.write_text(inlined, encoding="utf-8")
        export_input = str(tmp_copy)

    # Background mode (Requirement 4, item D): a "transparent" companion exports
    # a dark/light-safe raster (alpha channel, no forced white); "white"/absent
    # keeps the existing opaque-white export unchanged (AC 4.3, 4.4).
    background = _diagram_background_of(source)

    def _run_export(at_scale: float) -> None:
        cmd = [
            drawio,
            "--export",
            "--format",
            "png",
            "--scale",
            _format_scale(at_scale),
            "--border",
            EXPORT_BORDER,
            "--theme",
            EXPORT_THEME,
        ]
        # Opt-in Electron sandbox bypass for a confined dev host. Some sandboxed
        # environments (a hardened macOS seatbelt, a container without the setuid
        # chrome-sandbox) make the draw.io CLI fail at startup with "Failed to
        # initialize sandbox". Setting RULE_ENGINE_DRAWIO_NO_SANDBOX=1 passes
        # --no-sandbox so a raster can still be exported locally. It is OFF by
        # default, so CI and a normal desktop export are byte-for-byte unchanged;
        # the flag only affects Electron startup, never the rendered pixels.
        if os.environ.get("RULE_ENGINE_DRAWIO_NO_SANDBOX") == "1":
            cmd.append("--no-sandbox")
        if background == "transparent":
            cmd.append("--transparent")
        cmd += ["--output", str(out_png), export_input]
        subprocess.run(cmd, check=True, timeout=EXPORT_TIMEOUT)

    try:
        _run_export(scale)
        # G35 (1.11.0, FEAT-001): export-overshoot correction. The width model
        # in ``_canvas_width`` estimates a wrapped Flow/Legend box's render with
        # a fixed model-space allowance (``_WRAPPED_TEXT_RENDER_OVERSHOOT``), but
        # the draw.io CLI's real wrap render of some boxes runs a few px PAST that
        # estimate; multiplied by the mandatory upscale, that can push a flow
        # raster a handful of px over its budget (01-sep-context rendered 1608px
        # vs the 1600px flow budget — the estimate said 1600). Rather than inflate
        # the global allowance (which would re-scale and re-render every within-
        # budget golden — forbidden), measure the ACTUAL exported PNG width and,
        # when it exceeds the class budget, re-export ONCE at a scale corrected by
        # the real overshoot: ``scale * budget_px / actual_px`` (a hair tighter via
        # the 1px floor so rounding never lands back on the budget). This is
        # self-correcting from the real render and fires ONLY for a raster that
        # actually overshoots, so every within-budget golden exports exactly once
        # at the unchanged scale and stays byte-identical. The downscale correction
        # never trips the legibility floor in practice (it is a sub-1% nudge), and
        # an ``--max-width`` override opts out (the caller set the width
        # explicitly).
        if max_width_override is None:
            dclass_w = _diagram_class_of(source)
            budget_px = LANDSCAPE_MAX_WIDTH if dclass_w == "landscape" else FLOW_MAX_WIDTH
            actual_px = _png_width(out_png)
            if actual_px > budget_px:
                corrected = math.floor(scale * (budget_px - 1) / actual_px * 1000) / 1000
                if corrected >= MIN_EXPORT_SCALE and corrected < scale:
                    scale = corrected
                    _run_export(scale)
            # 1.20.0 (FB-FDE-2): the height analogue of the G35 correction above.
            scale = _correct_height_overshoot(out_png, scale, dclass_w, _run_export)
            # 1.13.0 phase 3 (item 13b): the size budget feeds the scale. The
            # byte size is only known AFTER rendering, so a PNG that overran its
            # class BYTE budget (SEP 12 at 527KB over the 500KB flow budget) is
            # re-exported ONCE or twice at a scale reduced by the area ratio
            # ``sqrt(budget/size)`` with a 5% margin, down to the legibility
            # floor. Fires ONLY for an over-budget PNG, so every within-budget
            # golden exports once at the unchanged scale and stays byte-identical.
            scale = _fit_size_budget(source, out_png, scale, dclass_w, _run_export)
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # Stamp the raster with the sha256 of the *source* .drawio bytes so the
    # raster gate can detect a PNG exported from a since-edited source
    # (stale-raster, R8.2). Provenance is written with the shared helper in
    # rule_engine.raster_gate, so the exporter and checker never disagree on the
    # chunk layout.
    _stamp_provenance(out_png, source)
    return out_png


#: draw.io writes a random per-export id (``ge-svg-<random>``) into some SVG builds;
#: it is the only run-to-run difference seen, so it is renumbered in first-use order.
_SVG_RANDOM_ID_RE = re.compile(r"ge-svg-[A-Za-z0-9_-]{6,}")


_SVG_STAMP_RE = re.compile(r"<!-- rule-engine source-sha256: [0-9a-f]+ -->\n")


def normalise_svg(text: str, digest: str) -> str:
    """Make a draw.io SVG export byte-stable and stamp it with the source hash.

    Renumbers any random ``ge-svg-<random>`` id in first-use order, unifies line
    endings, and inserts a ``source-sha256`` comment (the SVG twin of the PNG
    provenance chunk) before the root ``<svg`` element.
    """
    ids: dict[str, str] = {}

    def renumber(m: re.Match) -> str:
        return ids.setdefault(m.group(0), f"ge-svg-{len(ids) + 1}")

    text = _SVG_STAMP_RE.sub("", text.replace("\r\n", "\n"))
    text = _SVG_RANDOM_ID_RE.sub(renumber, text)
    marker = f"<!-- rule-engine source-sha256: {digest} -->\n"
    at = text.find("<svg")
    return text if at < 0 else text[:at] + marker + text[at:]


def export_svg_one(
    source: str | Path, repo_root: Path | None = None, drawio: str = "drawio"
) -> Path:
    """Export ``source`` (a .drawio) to ``source + '.svg'`` (opt-in, vector).

    Same asset handling as :func:`export_one` (a missing ``assets/vendor`` file is a
    :class:`MissingAssetError`; local icons are inlined into a temp copy). The class
    pixel and byte budgets are raster limits and do not apply to a vector file, so
    there is no scale search and no :class:`CanvasTooWideError`; the output is
    deterministic via :func:`normalise_svg`. Not part of the mandatory triple and
    not checked by the raster gate.
    """
    from rule_engine.raster_gate import source_sha256

    repo_root = asset_root(repo_root)
    source = Path(source)
    out_svg = Path(str(source) + ".svg")
    original = source.read_text(encoding="utf-8")
    missing = missing_assets(original, repo_root)
    if missing:
        raise MissingAssetError(source, missing)
    inlined = inline_local_images(original, repo_root)
    tmp_dir: str | None = None
    export_input = str(source)
    if inlined != original:
        export_tmp_dir = repo_root / EXPORT_TMP_SUBDIR
        export_tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_dir = tempfile.mkdtemp(dir=str(export_tmp_dir))
        tmp_copy = Path(tmp_dir) / f"{source.stem}.inlined.drawio"
        tmp_copy.write_text(inlined, encoding="utf-8")
        export_input = str(tmp_copy)
    cmd = [drawio, "--export", "--format", "svg", "--border", EXPORT_BORDER]
    cmd += ["--theme", EXPORT_THEME]
    if os.environ.get("RULE_ENGINE_DRAWIO_NO_SANDBOX") == "1":
        cmd.append("--no-sandbox")
    if _diagram_background_of(source) == "transparent":
        cmd.append("--transparent")
    cmd += ["--output", str(out_svg), export_input]
    try:
        subprocess.run(cmd, check=True, timeout=EXPORT_TIMEOUT)
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    raw = out_svg.read_text(encoding="utf-8")
    out_svg.write_text(normalise_svg(raw, source_sha256(source)), encoding="utf-8", newline="\n")
    return out_svg


def _format_scale(scale: float) -> str:
    """Format a scale for the draw.io CLI: an integer when whole, else 3 dp."""
    if math.isclose(scale, round(scale)):
        return str(int(round(scale)))
    return f"{scale:.3f}"


def _fit_size_budget(
    source: Path,
    out_png: Path,
    scale: float,
    dclass: str,
    run_export,
    max_retries: int = 2,
) -> float:
    """Re-export ``out_png`` at a smaller scale until it is within its class
    BYTE budget, or the floor / retry cap is reached (1.13.0 phase 3, item 13b).

    The byte size is known only after a render, so a PNG over the class budget
    (`MAX_SIZE_BYTES` flow / `LANDSCAPE_MAX_SIZE_BYTES` landscape) is re-exported
    at ``scale * sqrt(budget / size) * 0.95`` (the file size grows roughly with
    the pixel AREA, so the square-root targets the budget with a 5% margin),
    bounded below by :data:`MIN_EXPORT_SCALE` and at most ``max_retries`` times.
    Returns the final scale. A within-budget PNG is untouched (no re-export), so
    a golden that already fits stays byte-identical."""
    from rule_engine.raster_gate import LANDSCAPE_MAX_SIZE_BYTES, MAX_SIZE_BYTES

    budget = LANDSCAPE_MAX_SIZE_BYTES if dclass == "landscape" else MAX_SIZE_BYTES
    for _ in range(max_retries):
        try:
            size = out_png.stat().st_size
        except OSError:
            return scale
        if size <= budget:
            return scale
        corrected = scale * math.sqrt(budget / size) * 0.95
        if corrected >= scale or corrected < MIN_EXPORT_SCALE:
            return scale  # cannot reduce further without going below the floor
        scale = corrected
        run_export(scale)
    return scale


def _height_budget(dclass: str) -> int:
    """The raster gate's class-aware height ceiling (``raster_gate.height_budget``
    for this class): 3600 landscape, 1000 slide, 1600 otherwise."""
    from rule_engine.raster_gate import SLIDE_MAX_HEIGHT_PX

    if dclass == "slide":
        return SLIDE_MAX_HEIGHT_PX
    return LANDSCAPE_MAX_HEIGHT if dclass == "landscape" else FLOW_MAX_HEIGHT


def _correct_height_overshoot(out_png: Path, scale: float, dclass: str, run_export) -> float:
    """Re-export (at most three times) when the rendered PNG is taller than its class height budget.

    ``_canvas_height`` is a model-space estimate and draw.io crops a few model px
    beyond it (edge strokes, a label on the canvas edge), so a canvas the
    estimate puts at the budget can render a few px over and the raster gate then
    blocks a PNG the exporter reported OK (FB-FDE-2). The width has had this
    post-render correction since G35; this mirrors it: measure the real height
    and re-render at ``scale * (budget - 1) / actual``, floored to the 3 dp the CLI
    receives and re-measured (the border scales with the export, so one linear
    step is not exact). Fires only for an
    over-budget PNG (every within-budget golden exports once, unchanged) and
    never below the legibility floor. Returns the scale in force afterwards."""
    budget_px = _height_budget(dclass)
    # The CLI takes the scale to 3 dp (``_format_scale`` rounds to nearest), so a corrected
    # scale of 1.4946 is sent as 1.495 and renders TALLER than the target (3601 px against
    # a 3600 px budget). Floor the value to 3 dp and re-measure; the border scales with the
    # export, so a single linear correction is not exact either. Bounded at three rounds.
    for _ in range(3):
        actual_px = _png_height(out_png)
        if actual_px <= budget_px:
            return scale
        corrected = math.floor(scale * (budget_px - 1) / actual_px * 1000) / 1000
        if not MIN_EXPORT_SCALE <= corrected < scale:
            return scale
        run_export(corrected)
        scale = corrected
    return scale


def _png_height(png: Path) -> int:
    """The pixel height of a PNG from its IHDR chunk (0 when unreadable)."""
    try:
        head = png.read_bytes()[:24]
    except OSError:
        return 0
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return 0
    return int.from_bytes(head[20:24], "big")


def _png_width(png: Path) -> int:
    """The pixel width of a PNG from its IHDR chunk (0 when unreadable).

    Used by the G35 export-overshoot correction to read the ACTUAL rendered
    width (a 24-byte header read, no image library), so a raster that overran its
    budget by a few px of wrapped-text render overshoot is re-exported at a
    corrected scale."""
    try:
        head = png.read_bytes()[:24]
    except OSError:
        return 0
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return 0
    return int.from_bytes(head[16:20], "big")


def _stamp_provenance(png: Path, source: Path) -> None:
    """Insert the source .drawio sha256 into the exported PNG's tEXt chunk."""
    # Import lazily so the script still runs from a bare checkout that has not
    # installed the package on the path yet (the CLI-not-found path exits first).
    from rule_engine.raster_gate import insert_provenance, source_sha256

    digest = source_sha256(source)
    stamped = insert_provenance(png.read_bytes(), digest)
    png.write_bytes(stamped)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="export_raster",
        description="Export .drawio to .drawio.png with local icons inlined (D7 budget).",
    )
    # A source may be given as a positional (back-compat) OR via --file (the
    # convention every other rule-engine CLI uses: --file FILE). Theme 12 adds
    # --file so the whole CLI surface is consistent; the positional stays so no
    # existing caller breaks. --all is the mutually-exclusive "every example"
    # mode. Validation is manual below because argparse cannot put a repeatable
    # option and a positional in one mutually-exclusive group.
    parser.add_argument(
        "sources",
        nargs="*",
        default=[],
        help="one or more .drawio files to export (positional; or use --file)",
    )
    parser.add_argument(
        "--file",
        "-f",
        dest="files",
        action="append",
        default=[],
        metavar="FILE",
        help="a .drawio file to export; repeatable. Same effect as "
        "a positional argument, matching the other CLIs.",
    )
    parser.add_argument("--all", action="store_true", help="export every examples/**/*.drawio")
    parser.add_argument(
        "--repo-root",
        default=str(asset_root()),
        help="root under which image=assets/vendor/... paths resolve (default: CWD)",
    )
    parser.add_argument(
        "--drawio", default="drawio", help="path to the draw.io CLI (default: 'drawio' on PATH)"
    )
    parser.add_argument(
        "--max-width",
        type=int,
        default=None,
        metavar="PX",
        help="override the class width budget (Theme 13): export at "
        "min(1.5, (PX - 2*border) / W), with no legibility "
        "floor. Default: the class budget (1600 flow / 3600 "
        "landscape); an over-budget canvas fits down "
        "automatically either way.",
    )
    parser.add_argument(
        "--paper",
        choices=["a4"],
        default=None,
        help="A4 SOFT target (1.11.0 WS2): pull a small canvas down "
        "toward an A4-printable width (~1123px). Soft — the "
        "raster budget and the legibility floor always win, so "
        "A4 never inflates a canvas, never drops below the "
        "floor, and never overrides an over-budget fit. Default: "
        "off (unchanged export).",
    )
    parser.add_argument(
        "--format",
        choices=["png", "svg"],
        default="png",
        help="png (default, the published raster) or svg (opt-in vector via the same "
        "draw.io CLI: <name>.drawio.svg, deterministic, no pixel/byte budget, "
        "not part of the artifact triple or the raster gate)",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.format == "svg" and (args.max_width is not None or args.paper):
        print(
            "error: --max-width and --paper are raster options (use --format png)", file=sys.stderr
        )
        return 2

    repo_root = Path(args.repo_root)

    if shutil.which(args.drawio) is None and not Path(args.drawio).exists():
        print(f"error: draw.io CLI '{args.drawio}' not found on PATH", file=sys.stderr)
        return 2

    explicit = list(args.sources) + list(args.files)
    if args.all and explicit:
        print("error: --all cannot be combined with a file argument", file=sys.stderr)
        return 2
    if not args.all and not explicit:
        print("error: give a .drawio file (positional or --file), or --all", file=sys.stderr)
        return 2

    if args.all:
        sources: list[str] = sorted(
            glob.glob(str(repo_root / "examples" / "**" / "*.drawio"), recursive=True)
        )
    else:
        sources = explicit

    if not sources:
        print("error: no .drawio sources to export", file=sys.stderr)
        return 2

    failures = 0
    for src in sources:
        try:
            if args.format == "svg":
                out = export_svg_one(src, repo_root, args.drawio)
            else:
                out = export_one(
                    src, repo_root, args.drawio, max_width_override=args.max_width, paper=args.paper
                )
            size_kb = out.stat().st_size // 1024
            print(f"OK: {os.path.relpath(out, repo_root)} ({size_kb}KB)")
        except subprocess.CalledProcessError as exc:
            failures += 1
            print(f"FAILED: {src} (drawio exit {exc.returncode})", file=sys.stderr)
        except subprocess.TimeoutExpired:
            failures += 1
            print(f"FAILED: {src} (drawio timed out after {EXPORT_TIMEOUT}s)", file=sys.stderr)
        except CanvasTooWideError as exc:
            failures += 1
            print(f"FAILED: {exc}", file=sys.stderr)
        except MissingAssetError as exc:
            failures += 1
            print(f"FAILED: {exc}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
