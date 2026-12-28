"""Geometry: violations (split from the former rule_engine/geometry.py)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from rule_engine.geometry.captions import check_edge_crosses_container_label
from rule_engine.geometry.containers import SOLVER_BORDER_RIDE_TOL, check_edge_on_container_border
from rule_engine.geometry.edges import (
    check_corridor_sharing,
    check_edge_approach,
    check_edge_crosses_container,
    check_edge_crosses_label,
    check_edge_crosses_legend,
    check_edge_direction,
    check_edge_escapes_container,
    check_edge_float,
    check_edge_jog,
    check_edge_routing,
    check_entry_thirds,
    check_exit_thirds,
)
from rule_engine.geometry.model import Box, DiagramGeometry, EdgeGeom
from rule_engine.geometry.orthogonal import Point, leg_axis
from rule_engine.geometry.routes import (
    RAIL_CLEARANCE,
    RAIL_MIN_SPAN,
    edge_polyline,
    rail_penalty,
    segments_cross,
)


@dataclass(frozen=True)
class RouteCost:
    """The measured quality of a diagram's edge routing (lower is better).

    Ordered by weight: a crossing or a rail is a legibility defect, while turns and
    ink are economy. ``as_tuple`` gives the comparison key a scored router would
    minimise.
    """

    crossings: int = 0
    rails: int = 0
    rail_penalty: float = 0.0
    turns: int = 0
    ink: float = 0.0
    crossing_pairs: tuple[tuple[str, str], ...] = ()
    rail_pairs: tuple[tuple[str, str, int, float], ...] = ()
    #: 1.10.6: declared routing rules the diagram breaks (:func:`rule_violations`)
    #: — the linter's ERROR-class findings and its advisory routing WARNINGs.
    rule_errors: int = 0
    rule_warnings: int = 0
    violations: tuple[tuple[str, str], ...] = ()

    def as_tuple(self) -> tuple[int, int, int, float, int, float]:
        """Comparison key: rule errors ≫ rule warnings ≫ crossings ≫ rail_penalty
        ≫ turns ≫ ink.

        1.10.6 puts the declared rules first: a candidate that breaks a rule the
        linter reports (a run through an icon, a sliced caption, a leg leaving its
        container) never beats one that keeps them, however few crossings it has.
        Among rule-clean candidates the order is the 1.8.0 one. The graded
        ``rail_penalty`` (Σ penalty over rail runs, inversely proportional to
        clearance) ranks above turns rather than the binary ``rails`` count, so a
        run 2px from an icon ranks worse than one 30px away even though both are
        within :data:`RAIL_CLEARANCE`. The binary ``rails`` field is retained for
        ratchet readability but is not part of the ordering key.
        """
        return (
            self.rule_errors,
            self.rule_warnings,
            self.crossings,
            round(self.rail_penalty, 3),
            self.turns,
            round(self.ink),
        )

    def summary(self) -> str:
        return (
            f"rule_errors={self.rule_errors}  rule_warnings={self.rule_warnings}  "
            f"crossings={self.crossings}  rails={self.rails}  "
            f"rail_penalty={self.rail_penalty:.3f}  "
            f"turns={self.turns}  ink={self.ink / 1000:.1f}k"
        )


def route_cost(geo: DiagramGeometry) -> RouteCost:
    """Measure a diagram's routing: crossings, parallel rails, turns, ink.

    * **crossing** — a horizontal segment of one edge properly intersects a
      vertical segment of another. Two edges that share an endpoint are **not**
      exempt: diagram-standards sanctions a *shared trunk* — the two branches
      running together in one stub just outside the node — but the same sentence
      requires that "the branches never overlap". Sharing a trunk makes the
      branches **touch**, and touching is already excluded by
      :func:`segments_cross` (it tests the strict interior of both segments), so
      the trunk needs no exemption of its own. A genuine *crossing* between two
      branches of one fan-out is the defect that pattern exists to prevent: one
      branch's stub cutting through a sibling's turn leg because the two exit
      bands were ordered against their directions of travel. Exempting it hid
      four such crossings per HA landscape from the measurement.
    * **parallel rail** — a vertical run of at least :data:`RAIL_MIN_SPAN` passing
      within :data:`RAIL_CLEARANCE` of an unrelated node's side border, over that
      node's own vertical extent. diagram-standards forbids this outright ("no long
      vertical run parallel to a node column") because it reads as a second rail
      beside the services.
    * **turns** — interior vertices, summed over every edge.
    * **ink** — total Manhattan length of every route.
    """
    polys: dict[str, list[Point]] = {}
    edges: dict[str, EdgeGeom] = {}
    turns = 0
    ink = 0.0
    for e in geo.edges:
        poly = edge_polyline(geo, e)
        if len(poly) < 2:
            continue
        polys[e.id] = poly
        edges[e.id] = e
        turns += max(0, len(poly) - 2)
        ink += sum(
            abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(poly, poly[1:], strict=False)
        )

    crossings = 0
    crossing_pairs: list[tuple[str, str]] = []
    ids = sorted(polys)
    for a_i in range(len(ids)):
        for b_i in range(a_i + 1, len(ids)):
            i, j = ids[a_i], ids[b_i]
            n = sum(
                1
                for s1 in zip(polys[i], polys[i][1:], strict=False)
                for s2 in zip(polys[j], polys[j][1:], strict=False)
                if segments_cross(s1, s2)
            )
            if n:
                crossings += n
                crossing_pairs.append((i, j))

    # Each rail run records ``(eid, nid, span, clearance)`` — the clearance
    # (nearest gap between the vertical run and the node's side border) is kept
    # so a ``--detail`` view can display it and so the graded ``rail_penalty``
    # is summed from the *same* detection that produces the binary ``rails``
    # count. The two therefore stay consistent by construction: a run that is
    # counted as a binary rail (``clearance <= RAIL_CLEARANCE``) is the same run
    # whose graded :func:`rail_penalty` is added to ``rail_penalty_total`` — the
    # summed field, not the module-level function it calls.
    rail_pairs: list[tuple[str, str, int, float]] = []
    rail_penalty_total = 0.0
    seen = set()
    for eid, poly in polys.items():
        e = edges[eid]
        for a, b in zip(poly, poly[1:], strict=False):
            if leg_axis(a, b) != "V" or abs(b[1] - a[1]) < RAIL_MIN_SPAN:
                continue
            lo, hi = sorted((a[1], b[1]))
            for nid, box in sorted(geo.nodes.items()):
                if nid in (e.source, e.target) or box.bottom < lo or box.y > hi:
                    continue
                clearance = min(abs(a[0] - box.x), abs(a[0] - box.right))
                if clearance <= RAIL_CLEARANCE:
                    if (eid, nid) not in seen:
                        seen.add((eid, nid))
                        rail_pairs.append((eid, nid, int(abs(b[1] - a[1])), float(clearance)))
                        rail_penalty_total += rail_penalty(float(clearance))

    errors, warnings = rule_violations(geo)
    return RouteCost(
        crossings=crossings,
        rails=len(rail_pairs),
        rail_penalty=rail_penalty_total,
        turns=turns,
        ink=ink,
        crossing_pairs=tuple(crossing_pairs),
        rail_pairs=tuple(rail_pairs),
        rule_errors=len(errors),
        rule_warnings=len(warnings),
        violations=errors + warnings,
    )


# --------------------------------------------------------------------------- #
# Edge hygiene lint checks (1.10.5, Feature B). Pure predicates.
# --------------------------------------------------------------------------- #


def check_edge_crossing_excess(
    geo: DiagramGeometry, per_edge_allowance: float = 0.25
) -> list[tuple[str, str]]:
    """Return crossing edge-id pairs when the crossing count exceeds a per-diagram cap.

    Some crossings are unavoidable, but their number should stay proportional to
    the edge count. The cap is ``ceil(per_edge_allowance * E)`` where ``E`` is the
    number of routable edges; when the measured crossing count exceeds it, every
    crossing pair is reported as an offender (1.10.5 B2). Uses the same
    :func:`route_cost` crossing detection the scored router minimises, so the
    lint agrees with the router by construction. Below the cap: no findings.
    """
    crossings, n_edges, pairs = edge_crossing_stats(geo)
    if n_edges == 0:
        return []
    cap = math.ceil(per_edge_allowance * n_edges)
    if crossings <= cap:
        return []
    return pairs


#: Hard crossing cap for a ``landscape`` (1.10.7): more crossings than half the
#: routable edges is an ERROR, not a style nit. Calibrated across the shipped
#: corpus: the densest diagram crosses 0.22 x E (gcp/01, oci/01) and the HA
#: landscapes 3/21 = 0.14, while the 1.10.0 quick landscape — every edge
#: crossing another — measured 28/28 = 1.00. 0.5 leaves the corpus more than 2x
#: headroom and still blocks a landscape whose routing has collapsed.
HARD_CROSSING_RATIO = 0.5


def edge_crossing_stats(
    geo: DiagramGeometry,
) -> tuple[int, int, list[tuple[str, str]]]:
    """Return ``(crossings, routable_edges, sorted crossing pairs)``.

    The crossing count and pairs are :func:`route_cost`'s, so the lint and the
    scored router agree by construction; ``routable_edges`` counts edges with a
    resolvable polyline (two or more points)."""
    cost = route_cost(geo)
    n_edges = sum(1 for e in geo.edges if len(edge_polyline(geo, e)) >= 2)
    pairs = [tuple(sorted(pair)) for pair in cost.crossing_pairs]
    return cost.crossings, n_edges, pairs  # type: ignore[return-value]


def polyline_crossing_count(a: list[Point], b: list[Point]) -> int:
    """Number of strict H/V crossings between two polylines (``segments_cross``).

    Symmetric in its arguments; the same per-pair count :func:`route_cost` sums."""
    return sum(
        1
        for s1 in zip(a, a[1:], strict=False)
        for s2 in zip(b, b[1:], strict=False)
        if segments_cross(s1, s2)
    )


def edge_pair_double_crossings(geo: DiagramGeometry) -> list[tuple[str, str, int]]:
    """Edge pairs whose routes cross 2 or more times, as sorted ``(id, id, n)``.

    Geometry only and deterministic: edges with a resolvable polyline, ids
    sorted, so the result never depends on declaration order."""
    polys: dict[str, list[Point]] = {}
    for e in geo.edges:
        poly = edge_polyline(geo, e)
        if len(poly) >= 2:
            polys[e.id] = poly
    ids = sorted(polys)
    out: list[tuple[str, str, int]] = []
    for a_i, i in enumerate(ids):
        for j in ids[a_i + 1 :]:
            n = polyline_crossing_count(polys[i], polys[j])
            if n >= 2:
                out.append((i, j, n))
    return out


def cross_band_edge_ids(geo: DiagramGeometry) -> frozenset:
    """The ids of edges that span two DISJOINT top-level container clusters
    (G34, 1.11.0). See :func:`cross_band_edge_count` for the full rationale; this
    returns the id SET so a caller can tell which crossing pairs involve a
    cross-band leg."""
    conts = geo.containers
    if not conts:
        return frozenset()

    def _inside(a: Box, b: Box) -> bool:
        return b.x <= a.x and a.x + a.w <= b.x + b.w and b.y <= a.y and a.y + a.h <= b.y + b.h

    top_ids = []
    for cid, c in conts.items():
        enclosed = any(
            oid != cid and _inside(c, o) and (o.w * o.h) > (c.w * c.h) for oid, o in conts.items()
        )
        if not enclosed:
            top_ids.append(cid)

    def _cluster(node_id: str) -> str | None:
        # The top-level container (smallest by area, when nested boxes overlap)
        # whose box contains the node centre, or None when the node is in no
        # top-level container (a bare external actor). A bare node is NOT a
        # band, so it never makes an edge "cross-band" — the relief is for edges
        # that span two distinct CONTAINER bands, not every edge to a loose
        # external icon.
        box = geo.nodes.get(node_id)
        if box is None:
            return None
        cx, cy = box.x + box.w / 2.0, box.y + box.h / 2.0
        best = None
        best_area = None
        for cid in top_ids:
            c = conts[cid]
            if c.x <= cx <= c.x + c.w and c.y <= cy <= c.y + c.h:
                area = c.w * c.h
                if best_area is None or area < best_area:
                    best, best_area = cid, area
        return best

    # At least TWO distinct top-level container bands must exist for an edge to
    # be cross-band; a diagram with a single account box (the collapsed-routing
    # quick landscape: one boundary, every other node a bare actor) has no
    # second band, so every edge is intra-cluster and the count is 0 — the hard
    # cap bites unchanged on a genuinely collapsed diagram.
    if len(top_ids) < 2:
        return frozenset()

    out = set()
    for e in geo.edges:
        if len(edge_polyline(geo, e)) < 2:
            continue
        cs, ct = _cluster(e.source), _cluster(e.target)
        # Cross-band ONLY when BOTH endpoints sit in a (different) top-level
        # container band. An endpoint in no container (a loose external actor)
        # never qualifies.
        if cs is not None and ct is not None and cs != ct:
            out.add(e.id)
    return frozenset(out)


def cross_band_crossing_count(geo: DiagramGeometry) -> int:
    """Count crossing PAIRS in which at least one edge is cross-band (G34).

    These are the crossings the dense-external as-built unavoidably incurs when
    the account reaches several disjoint external sibling bands: a cross-band leg
    traversing the gap to a band crosses both other cross-band legs AND the
    internal account edges it passes. Excusing exactly these pairs (and no
    internal-only pair) gives the landscape hard cap headroom that scales with a
    diagram's genuine external-integration complexity, while an
    internally-collapsed routing — whose crossings are internal-only — still
    trips the cap. Zero for any diagram without external sibling bands (no
    cross-band edge exists), so goldens and HA landscapes are unaffected."""
    cb = cross_band_edge_ids(geo)
    if not cb:
        return 0
    _, _, pairs = edge_crossing_stats(geo)
    return sum(1 for a, b in pairs if a in cb or b in cb)


def cross_band_edge_count(geo: DiagramGeometry) -> int:
    """Count edges that span between two DISJOINT top-level container clusters
    (G34, 1.11.0, FEAT-002).

    This is the structural signature of a **cross-band / external-integration**
    edge: one endpoint lives in the main nested account cluster and the other in
    a disjoint external sibling band (``peer_account`` / ``external_cloud`` box
    drawn beside the account), so the edge MUST traverse the gap between them.
    Such edges unavoidably cross one another on a dense as-built with many
    external integrations — that crossing field is not a "collapsed routing", it
    is the honest cost of showing every integration on one wall. It is used only
    to grant the landscape hard-cap (``edge-crossing-excess``) extra headroom
    proportional to a diagram's genuine external-integration count; it never
    affects a diagram with no external sibling bands (every endpoint then shares
    the one account cluster, so the count is 0 and the cap is unchanged).

    A node's *cluster* is the TOP-LEVEL container (one nested in no other
    container) whose box geometrically contains it; a node in no top-level
    container is its own singleton cluster (keyed by its id). An edge is
    cross-band when its two endpoints resolve to different clusters. Deterministic
    and purely geometric, so the linter and any caller agree by construction.
    """
    conts = geo.containers
    if not conts:
        return 0

    # Top-level containers: those not strictly inside another container.
    def _inside(a: Box, b: Box) -> bool:
        return b.x <= a.x and a.x + a.w <= b.x + b.w and b.y <= a.y and a.y + a.h <= b.y + b.h

    top_ids = []
    for cid, c in conts.items():
        enclosed = any(
            oid != cid and _inside(c, o) and (o.w * o.h) > (c.w * c.h) for oid, o in conts.items()
        )
        if not enclosed:
            top_ids.append(cid)

    def _cluster(node_id: str) -> str:
        box = geo.nodes.get(node_id)
        if box is None:
            return f"__node__{node_id}"
        cx, cy = box.x + box.w / 2.0, box.y + box.h / 2.0
        # Smallest top-level container whose box contains the node centre.
        best = None
        best_area = None
        for cid in top_ids:
            c = conts[cid]
            if c.x <= cx <= c.x + c.w and c.y <= cy <= c.y + c.h:
                area = c.w * c.h
                if best_area is None or area < best_area:
                    best, best_area = cid, area
        return best if best is not None else f"__node__{node_id}"

    n = 0
    for e in geo.edges:
        if len(edge_polyline(geo, e)) < 2:
            continue
        if _cluster(e.source) != _cluster(e.target):
            n += 1
    return n


def rule_violations(
    geo: DiagramGeometry,
) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]:
    """Return ``(errors, warnings)``: every declared ROUTING rule a diagram breaks.

    The layout engine used to accept a candidate on six geometry rules (its
    repair oracle) and choose between candidates on crossings, rails, turns and
    ink alone — so a route that cut an icon (an ``edge-routing`` ERROR), sliced a
    caption, rode a border or left its container scored exactly like a clean one,
    and only the linter, after the fact, could tell. This is the linter's own view
    of the same geometry, reduced to two counts the solver and the placement loop
    minimise BEFORE crossings (``RouteCost.as_tuple``). The engine therefore picks
    the variant and the placement that keep the declared rules, rather than the
    one that merely crosses least (1.10.6).

    ``errors`` are the findings the engine must not ship: an ``edge-routing`` run
    through an unrelated icon or into its own target from the wrong side, and the
    repair oracle's own **blocking** routing rules (``edge-direction``,
    ``edge-float``, ``corridor-sharing``). Counting the oracle's blocking rules as
    errors keeps the scored objective CONSISTENT with the oracle: a candidate the
    oracle will block (e.g. an unrepairable ``corridor-sharing`` fan-out) can
    never out-score one it accepts merely because it has fewer advisory warnings
    — the regression that let a hub fan-out pick a band assignment the repair loop
    could not fix. ``warnings`` are the advisory routing rules the linter reports
    but does not block on. Each entry is ``(rule, offender)``; the tuples are
    sorted, so the counts are deterministic."""
    errors: list[tuple[str, str]] = []
    warnings: list[tuple[str, str]] = []
    for eid, reason in check_edge_routing(geo):
        bucket = errors if ("through-" in reason or reason.startswith("pierces-")) else warnings
        bucket.append(("edge-routing", f"{eid}:{reason}"))
    for eid, reason in check_edge_direction(geo):
        errors.append(("edge-direction", f"{eid}:{reason}"))
    for eid in check_edge_float(geo):
        errors.append(("edge-float", str(eid)))
    # corridor-sharing is a BLOCKING oracle rule (repair.py `_BLOCKING_RULES`), so
    # it ranks with the errors — the solver must avoid it before it minimises
    # crossings, or it can pick a route the oracle then refuses (1.10.6 fix).
    for finding in check_corridor_sharing(geo):
        errors.append(("corridor-sharing", repr(finding)))
    advisory = (
        ("edge-crosses-label", check_edge_crosses_label),
        # 1.13.0: the solver scores the frozen pre-1.13.0 caption-band and
        # border-ride models (text_metrics / SOLVER_BORDER_RIDE_TOL); lint
        # reports the tighter ones, so engine output is not moved by them.
        (
            "edge-crosses-container-label",
            lambda g: check_edge_crosses_container_label(g, solver=True),
        ),
        ("edge-crosses-container", check_edge_crosses_container),
        (
            "edge-on-container-border",
            lambda g: check_edge_on_container_border(g, tol=SOLVER_BORDER_RIDE_TOL),
        ),
        ("edge-escapes-container", check_edge_escapes_container),
        ("edge-crosses-legend", check_edge_crosses_legend),
        ("edge-jog", check_edge_jog),
        ("exit-thirds", check_exit_thirds),
        ("entry-thirds", check_entry_thirds),
        ("edge-approach", check_edge_approach),
    )
    for rule, fn in advisory:
        for finding in fn(geo):
            # FEAT-004 (1.13.0): two contacts on the SAME point of one face
            # (``exits-identical`` / ``entries-identical``) are a lint ERROR
            # (FEAT-002), so the solver and the repair oracle rank them with
            # the errors and never prefer such a candidate.
            if rule in ("exit-thirds", "entry-thirds") and "-identical" in str(finding[1]):
                errors.append((rule, repr(finding)))
            else:
                warnings.append((rule, repr(finding)))
    return tuple(sorted(errors)), tuple(sorted(warnings))
