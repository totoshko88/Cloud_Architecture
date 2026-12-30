"""Diagram geometry model and geometry-aware lint checks.

Round-2 review findings D2/D3/D6 observed that several diagram-standards rules
(`container-padding`, `edge-routing`, grid rhythm) were prose-only: the CLI
`.drawio` parser extracted topology (node names, edge labels, icons) but **no
coordinates**, so the linter could not actually evaluate layout quality on a real
file. This module adds a light geometry model harvested from the ``.drawio`` XML
and the pure, side-effect-free predicates that operate on it.

Design constraints learned while calibrating against the golden examples:

- **Only top-level nodes participate.** A vertex nested inside another node (an
  embedded OCI stencil group's sub-cells) is that node's glyph geometry, not a
  diagram node — exactly the rule the node-count parser already applies. The
  boundary/container detection mirrors ``cli._parse_drawio`` (REVIEW.md C4).
- **Absolute coordinates.** draw.io child geometry is relative to the parent, so
  a node placed inside a boundary container carries container-relative x/y. We
  resolve absolute origins by walking the parent chain.
- **Edge-routing must not raise false positives.** draw.io renders orthogonal
  edges and routes around nodes; a naive straight-line center-to-center test
  wrongly flags a valid edge that the author routed around a node with explicit
  waypoints (verified on the GCP/OCI golden examples, edge ``e5``). The
  conservative rule here therefore only flags an edge when it is **not**
  orthogonal, or when a **waypoint-free** edge would pass straight through an
  unrelated node between its real contact points. An edge carrying explicit
  ``<mxPoint>`` waypoints is treated as deliberately routed.

Public interface::

    build_geometry(page) -> DiagramGeometry            # page: drawio_model.Page
    check_grid_alignment(geo, grid=10)  -> list[str]   # misaligned node ids
    check_node_overlap(geo)             -> list[tuple]  # overlapping id pairs
    check_container_padding(geo, pad=10)-> list[tuple]  # (node, container, pad)
    check_edge_routing(geo)             -> list[tuple]  # (edge_id, reason)
"""

# ruff: noqa: F401
from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from rule_engine import text_metrics as _tm
from rule_engine.constants import NODE_DECORATION_PREFIXES as _OVERLAY_RING_PREFIX
from rule_engine.constants import ROOT_LAYER_ID as _ROOT_LAYER_ID
from rule_engine.constants import is_boundary_container_style as _is_boundary_style
from rule_engine.constants import is_text_cell_style as _is_text_style
from rule_engine.diagram_layout import COL_STEP, CONTAINER_PAD, STAIR_STEP
from rule_engine.drawio_model import Page, absolute_origin
from rule_engine.geometry.captions import (
    _CAPTION_CLEARANCE,
    _CAPTION_TEXT_CHAR_W,
    _CONTAINER_LABEL_INSET,
    _DRAWIO_LABEL_SPACING,
    BAND_GROUP_CAPTION_BAND,
    CONTAINER_LABEL_BAND,
    FLOW_GROUP_CAPTION_BAND,
    _container_caption_width,
    _style_value,
    caption_band,
    caption_box,
    caption_lines,
    caption_text_extent,
    check_edge_crosses_container_label,
    container_caption_geom,
    free_caption_x0,
    group_caption_band,
    node_caption_box,
    node_footprint,
    polyline_cuts_container_caption,
    vertical_caption_cuts,
    wrap_caption,
)
from rule_engine.geometry.collinear import (
    _COLLINEAR_KIND_RANK,
    COLLINEAR_GAP,
    COLLINEAR_MIN_LEN,
    COLLINEAR_OFFSET,
    CROSS_SOURCE_OVERLAP_MIN,
    _same_face_trunk,
    check_edge_crosses_own_label,
    check_pin_crosses_caption,
    collinear_edge_findings,
    collinear_edge_pairs,
    fan_trunk_long_runs,
)
from rule_engine.geometry.containers import (
    _BORDER_RIDE_MIN_LEN,
    _BORDER_RIDE_TOL,
    _CONTAINER_COLOUR_TOKENS,
    _CONTAINER_SCOPE_CATEGORY,
    _CONTAINER_SIGNATURE_TOKENS,
    _HEX_RE,
    _SPACING_TOKENS,
    _TEXT_CELL_RE,
    CANVAS_ASPECT_MAX,
    CANVAS_MAX_EMPTY_RECT,
    CANVAS_MIN_COVERAGE,
    DEAD_SPACE_RATIO,
    EMPTY_RECT_CELL,
    OUTER_DEAD_SPACE_RATIO,
    SOLVER_BORDER_RIDE_TOL,
    _boxes_intersect,
    _container_nesting,
    _container_scope_category,
    _distinct,
    _norm_token,
    _style_tokens,
    _tightest_enclosing,
    canvas_empty_rect,
    check_canvas_quality,
    check_caption_outside_container,
    check_caption_overlap,
    check_container_caption_empty,
    check_container_caption_overflow,
    check_container_caption_struck,
    check_container_dead_space,
    check_container_overlap,
    check_container_padding,
    check_container_style,
    check_edge_on_container_border,
    check_geometric_containment,
    check_grid_alignment,
    check_legend_boundary_coverage,
    check_node_caption_over_container_caption,
    check_node_connectivity,
    check_node_overlap,
    check_scope_placement,
    check_sibling_size_uniformity,
    check_text_padding,
    classify_container_kinds,
    container_caption_need,
    container_caption_rect,
    graph_components,
    is_outer_container,
    largest_empty_rect,
)
from rule_engine.geometry.edges import (
    LEGEND_HEADINGS,
    _collect_face_contacts,
    _even_fractions,
    _face_of_contact,
    _leg_hits_box,
    _long_runs,
    caption_text_box,
    check_arrow_style,
    check_corridor_sharing,
    check_detour_hook,
    check_edge_approach,
    check_edge_bidirectional,
    check_edge_crosses_container,
    check_edge_crosses_label,
    check_edge_crosses_legend,
    check_edge_crosses_obstacle,
    check_edge_crosses_title,
    check_edge_direction,
    check_edge_escapes_container,
    check_edge_float,
    check_edge_jog,
    check_edge_routing,
    check_edge_strikes_own_text,
    check_entry_thirds,
    check_exit_thirds,
    check_legend_placement,
    check_parallel_trunks,
    check_port_bunching,
    check_route_wraps,
    check_structural_integrity,
    distribute_ports,
    offset_parallel_trunks,
)
from rule_engine.geometry.markers import (
    _MARKER_SLIDE_LIMIT,
    DETOUR_HOOK_COEFF,
    LONG_EDGE_MARKER_LEN,
    LONG_EDGE_MARKER_OFFSET,
    MARKER_BADGE_RADIUS,
    MARKER_BORDER_CLEARANCE,
    MARKER_EDGE_CLEARANCE,
    MARKER_MIN_SEP,
    MARKER_NUDGE_STEP,
    PARALLEL_TRUNK_OFFSET,
    _default_label_pos,
    _dist_point_segment,
    _dist_to_foreign_edges,
    _edge_contacts,
    _edge_polylines,
    _marker_edges,
    _markers_on_borders,
    _text_label_edges,
    check_marker_collision,
    check_marker_icon_collision,
    check_marker_label_collision,
    check_marker_on_container_border,
    check_marker_on_container_caption,
    check_marker_on_edge,
    check_marker_on_group_border,
    check_text_label_on_container_border,
    check_text_label_on_container_caption,
    marker_anchor,
    marker_anchors,
    near_source_label_pos,
    pin_long_marker_label_pos,
    resolve_marker_collisions,
    text_label_boxes,
    with_long_markers_pinned,
)
from rule_engine.geometry.model import (
    _SPILL_REACH,
    CAPTION_LINE_H,
    GRID,
    LABEL_BAND,
    Box,
    DiagramGeometry,
    EdgeGeom,
    _box_inside,
    _style_num,
    _style_token,
    build_geometry,
)
from rule_engine.geometry.orthogonal import (
    _FACE_EPS,
    _FACE_NORMAL,
    _LEGAL_ENTRY_FACES,
    _LEGAL_EXIT_FACES,
    _SEGMENT_SAMPLE_STEP,
    AXIS_EPS,
    BORDER_RIDE_INSIDE,
    BORDER_RIDE_OUTSIDE,
    Point,
    _approach_pierces_target,
    _departure_pierces_source,
    _face_normal,
    _orthogonal_knee,
    collapse_collinear,
    contact_faces,
    force_contact_axis,
    grid_resolve_contact,
    insert_orthogonal_corners,
    leg_axis,
    orthogonalise_route,
    pin_is_legal,
    required_leg_axis,
    segment_crosses_box,
    segment_rides_box_border,
    snap,
    stretch_contact_approach,
)
from rule_engine.geometry.routes import (
    RAIL_CLEARANCE,
    RAIL_MIN_SPAN,
    content_bbox,
    edge_polyline,
    is_node_edge,
    rail_penalty,
    segments_cross,
)
from rule_engine.geometry.violations import (
    HARD_CROSSING_RATIO,
    RouteCost,
    check_edge_crossing_excess,
    cross_band_crossing_count,
    cross_band_edge_count,
    cross_band_edge_ids,
    edge_crossing_stats,
    edge_pair_double_crossings,
    polyline_crossing_count,
    route_cost,
    rule_violations,
)
