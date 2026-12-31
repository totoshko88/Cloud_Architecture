"""Diagram & Inventory Rule Engine — Linter.

This module implements the lint ruleset engine defined by the authoritative
ruleset ``.kiro/steering/diagram-lint.md`` (Requirement 7). It evaluates a
single artifact (a diagram, a Markdown document, or a snapshot file) against
every applicable rule, assigns each finding a severity of ``CRITICAL``,
``ERROR``, or ``WARNING``, and reports publication eligibility.

Public interface::

    lint(artifact) -> {
        "findings": [ { "rule": str, "severity": str }, ... ],
        "eligible_for_publication": bool,   # True iff zero CRITICAL and zero ERROR
    }

An artifact is eligible for publication if and only if it has zero CRITICAL and
zero ERROR findings; WARNING findings never block publication (Requirement 7
AC2–AC3).

The ruleset-unavailable behavior (Requirement 7 AC14) and the ``rule-engine-lint``
CLI entry point (see :mod:`rule_engine.cli`) are implemented alongside the rule
engine here: :func:`lint_with_ruleset` and :func:`ruleset_available` guard every
evaluation on the presence and readability of the authoritative ruleset
``.kiro/steering/diagram-lint.md``. When the ruleset is missing or unreadable the
Linter returns a ``ruleset-unavailable`` error and reports every evaluated
artifact as blocked from publication.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# honest-gates 1.7.0 (task 10.3): the ``frontmatter`` and ``secret-safety`` rules
# delegate to the shared single-source modules rather than to substring lists.
# ``kb_validator`` implements the whole ``kb-frontmatter.md`` contract; ``secret_safety``
# is the one secret vocabulary the Collector, Normalizer and Linter share (design §5),
# so the redactor and the Linter cannot disagree about what a secret is. The pre-1.7
# substring scan (``constants.SECRET_CONTENT_MARKERS`` via ``_content_has_secret``) is
# gone: it produced both false CRITICALs on metadata and false negatives on real secrets.
from rule_engine import contrast as _contrast
from rule_engine import cvd as _cvd
from rule_engine import edge_metrics as _edge_metrics
from rule_engine import kb_validator as _kb_validator
from rule_engine import naming as _naming
from rule_engine import secret_safety as _secret_safety
from rule_engine.edge_metrics import _FLOW_STEP_RE, flow_step_numbers
from rule_engine.slide import DIAGRAM_CLASS_SLIDE, SlideSpec, pt_for
from rule_engine.typed_classes import (
    COMPARISON_PANEL_NODE_CAP,
    DIAGRAM_CLASS_COMPARISON,
    DIAGRAM_CLASS_TOPOLOGY,
    TOPOLOGY_NODE_CAP,
    over_cap_panels,
    panel_node_counts,
)

# ---------------------------------------------------------------------------
# Severities and rule names
# ---------------------------------------------------------------------------


class Severity(str, Enum):  # noqa: UP042
    """Lint finding severity scale (``diagram-lint.md`` — Severity Scale)."""

    CRITICAL = "CRITICAL"
    ERROR = "ERROR"
    WARNING = "WARNING"


# The two diagram classes. ``flow`` (default) keeps every legacy rule exactly
# as before, so all pre-1.3.0 artifacts lint unchanged. ``landscape`` branches
# the node-count severity and enables the pair-contract and overlay rules.
# (Defined here, ahead of ``RuleSpec``, because ``RuleSpec.severity_for`` uses
# ``DIAGRAM_CLASS_FLOW`` as a default argument.)
DIAGRAM_CLASS_FLOW = "flow"
DIAGRAM_CLASS_LANDSCAPE = "landscape"


# ---------------------------------------------------------------------------
# Rule registry model (honest-gates 1.7.0, task 10.1 / R1.13, R10.1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RuleSpec:
    """Declarative description of one lint rule.

    A rule's per-class and per-reason severity escalations move out of the
    predicate bodies and into data here, so the ``diagram-lint.md`` rule table
    (parsed by the sync test, R10.1) and the runtime severities can be checked
    against one another, and so a predicate only has to report *what* it found
    (the offender ids and a reason) rather than *how severe* the class makes it.

    Attributes
    ----------
    name:
        The stable rule name (``node-count``, ``edge-direction``, …).
    default:
        The severity when the condition holds on a ``flow`` diagram — the rule's
        baseline severity, and the value exported through ``RULE_SEVERITIES``.
    landscape:
        The severity when the condition holds on a ``landscape`` diagram, when
        it differs from ``default``. ``None`` means the class does not change the
        severity. This replaces the per-predicate ``if landscape: return
        Severity.ERROR`` branches for ``container-padding``, ``edge-direction``,
        ``edge-float``, ``entry-thirds`` and ``container-overlap``.
    reason_escalations:
        A mapping of reason *substring* → severity. When a finding's ``reason``
        contains one of these keys, that severity applies (independent of
        class). This models the ``edge-routing`` escalation, where an
        icon-crossing reason (``knee-through-``, ``straight-through-``,
        ``pierces-target-``) is an ERROR on either class while a bare
        non-orthogonal edge stays a WARNING.
    """

    name: str
    default: Severity
    landscape: Severity | None = None
    reason_escalations: Mapping[str, Severity] = field(default_factory=dict)

    def severity_for(self, diagram_class: str = DIAGRAM_CLASS_FLOW, reason: str = "") -> Severity:
        """Resolve the severity for one finding of this rule.

        A matching ``reason_escalations`` substring wins first (a routing
        icon-crossing is an ERROR regardless of class), then the ``landscape``
        class escalation, otherwise the ``default``.
        """
        if reason and self.reason_escalations:
            for marker, sev in self.reason_escalations.items():
                if marker in reason:
                    return sev
        if (
            self.landscape is not None
            and (diagram_class or DIAGRAM_CLASS_FLOW).lower() == DIAGRAM_CLASS_LANDSCAPE
        ):
            return self.landscape
        return self.default


@dataclass(frozen=True)
class RuleHit:
    """One finding produced by a rule predicate.

    A predicate may return a single ``RuleHit``, a list of them, or (for
    backward compatibility with programmatic callers) a bare ``bool`` /
    ``Severity``. The offender ids and the reason are the values the geometry
    checks already compute today and the pre-1.7.0 ``lint()`` threw away.

    Attributes
    ----------
    offenders:
        The identifiers of the offending node(s), edge(s) or container(s).
    reason:
        A short machine-readable reason string (e.g. ``knee-through-rds`` or a
        constraint name), also used to resolve ``reason_escalations``.
    severity:
        An explicit severity override for this hit (used by ``node-count``,
        whose severity depends on the node count, not the class alone). ``None``
        means "use the RuleSpec's ``severity_for``".
    """

    offenders: tuple[str, ...] = ()
    reason: str = ""
    severity: Severity | None = None


# A predicate returns a hit or hits, a bare bool, or an explicit Severity.
_PredicateResult = RuleHit | list[RuleHit] | bool | Severity


# Stable rule names, aligned with the authoritative ruleset table.
RULE_NODE_COUNT = "node-count"
RULE_EDGE_LABEL = "edge-label"
RULE_NODE_QUOTE = "node-quote"
RULE_LEGEND_PRESENT = "legend-present"
RULE_COMPANION_DOC = "companion-doc"
RULE_FRONTMATTER = "frontmatter"
RULE_ICON_RESOLVED = "icon-resolved"
RULE_SECRET_SAFETY = "secret-safety"
RULE_TITLE_VERSIONED = "title-versioned"
RULE_MERMAID_TYPE = "mermaid-type"
RULE_MIN_FONT_SIZE = "min-font-size"
RULE_GRID_ALIGNMENT = "grid-alignment"
RULE_CONTAINER_PADDING = "container-padding"
RULE_CONTAINER_DEAD_SPACE = "container-dead-space"
RULE_CANVAS_QUALITY = "canvas-quality"
RULE_EDGE_ROUTING = "edge-routing"
RULE_NODE_OVERLAP = "node-overlap"
RULE_ARROW_STYLE = "arrow-style"
RULE_ORPHAN_LANDSCAPE = "orphan-landscape"
RULE_UNKNOWN_DIAGRAM_CLASS = "unknown-diagram-class"
RULE_SUMMARY_OF_UNRESOLVED = "summary-of-unresolved"
# slide class (1.20.0, opt-in): every ``slide-*`` rule is inert unless the
# companion declares ``diagram_class: slide``.
RULE_SLIDE_CONFIG = "slide-config"
# comparison class (1.20.0, opt-in): inert unless ``diagram_class: comparison``.
RULE_PANEL_NODE_COUNT = "panel-node-count"
RULE_SLIDE_WIDTH = "slide-width"
RULE_SLIDE_ASPECT = "slide-aspect"
RULE_SLIDE_MIN_PT = "slide-min-pt"
RULE_SLIDE_CAPTION_WRAP = "slide-caption-wrap"
# 1.23.0 PR A4: slide-scale readability, inert off the slide / topology classes.
RULE_PARALLEL_EDGE_MIN_GAP = "parallel-edge-min-gap"
RULE_MARKER_OVERLAPS_EDGE_LABEL = "marker-overlaps-edge-label"
RULE_BADGE_OVER_ARROWHEAD = "badge-over-arrowhead"
RULE_OVERLAY_LEGEND_COVERAGE = "overlay-legend-coverage"
# flow-steps-off-canvas (1.20.0, FB-HM-1): a short flow keeps its steps in the companion.
RULE_FLOW_STEPS_OFF_CANVAS = "flow-steps-off-canvas"
# 1.27.0 (research/48): the mirror, a long Flow list drawn on the canvas of a flow diagram.
RULE_FLOW_STEPS_LONG = "flow-steps-long"
# emphasis vocabulary (1.20.0, opt-in): inert unless a cell carries ``emphasis=``.
RULE_EMPHASIS_LEGEND_COVERAGE = "emphasis-legend-coverage"
# overlay-rendered (1.14.0, RE-FB-001): Legend and canvas disagree about an overlay.
RULE_OVERLAY_RENDERED = "overlay-rendered"
# indistinguishable-role-glyphs (1.14.0, RE-FB-002): look-alike glyphs, no badge.
RULE_INDISTINGUISHABLE_ROLE_GLYPHS = "indistinguishable-role-glyphs"
# icon-honesty (1.22.0, FB-69 / FB-89): a generic fallback or a foreign-vendor icon.
RULE_ICON_HONESTY = "icon-honesty"
# caption-icon-match / step-target-drawn (1.23.0, FB-112 / FB-124): caption and Flow prose vs drawn roles.
RULE_CAPTION_ICON_MATCH = "caption-icon-match"
RULE_STEP_TARGET_DRAWN = "step-target-drawn"
# multi-az-service-duplicated / implausible-flow (1.23.0, FB-112): zone scope and deny-listed flows.
RULE_MULTI_AZ_SERVICE_DUPLICATED = "multi-az-service-duplicated"
RULE_IMPLAUSIBLE_FLOW = "implausible-flow"
# callout-duplicates-flow / callout-anchor-distance / fact-unsourced (1.24.0, FB-126, FB-131).
RULE_CALLOUT_DUPLICATES_FLOW = "callout-duplicates-flow"
RULE_CALLOUT_ANCHOR_DISTANCE = "callout-anchor-distance"
RULE_FACT_UNSOURCED = "fact-unsourced"
RULE_CONTAINER_OVERLAP = "container-overlap"
RULE_EDGE_DIRECTION = "edge-direction"
RULE_TEXT_PADDING = "text-padding"
RULE_CORRIDOR_SHARING = "corridor-sharing"
RULE_EDGE_FLOAT = "edge-float"
RULE_EXIT_THIRDS = "exit-thirds"
RULE_ENTRY_THIRDS = "entry-thirds"
RULE_EDGE_CROSSES_LABEL = "edge-crosses-label"
RULE_EDGE_CROSSES_CONTAINER_LABEL = "edge-crosses-container-label"
RULE_EDGE_CROSSES_CONTAINER = "edge-crosses-container"
RULE_EDGE_CROSSES_TITLE = "edge-crosses-title"
RULE_EDGE_ON_CONTAINER_BORDER = "edge-on-container-border"
RULE_GEOMETRIC_CONTAINMENT = "geometric-containment"
# 1.11.0 ITEM A. The geometry companion to the layout() SpecError:
#   scope-placement — a node drawn geometrically inside a boundary STRICTER than
#                     its EFFECTIVE role scope allows, independent of the
#                     declared container (a global/edge service inside a
#                     region/VPC, a regional service inside a VPC, a VPC-scoped
#                     service outside every VPC, or an external actor/system
#                     inside the account). ERROR on a network diagram, WARNING
#                     otherwise. Lint-only (NOT in rule_violations / the solver
#                     oracle).
RULE_SCOPE_PLACEMENT = "scope-placement"
# 1.13.0: a numbered flow-marker on a decorative flow/band group frame
# (WARNING, both classes) — the group sibling of marker-on-container-border.
RULE_MARKER_ON_GROUP_BORDER = "marker-on-group-border"
# 1.13.0: an overlay=supporting node that nevertheless carries a numbered
# data-flow edge (WARNING, both classes).
RULE_SUPPORTING_DATA_EDGES = "supporting-data-edges"
RULE_LEGEND_PLACEMENT = "legend-placement"
RULE_FLOW_LEGEND = "flow-legend"
RULE_COMPANION_MARKER_REF = "companion-marker-ref"
RULE_NODE_CONNECTIVITY = "node-connectivity"
RULE_EDGE_APPROACH = "edge-approach"
# honest-gates 1.7.0 (task 10.2): three new rules.
#   parse-error   — the artifact could not be parsed (R1.8/R1.9); a Blocking
#                   ERROR that short-circuits every other rule for that artifact.
#   edge-endpoint — an edge references a missing/dangling source or target
#                   (R1.10); WARNING for flow, ERROR for landscape.
#   source-format — a diagram authored in a non-canonical source (.puml/.mmd);
#                   draw.io is the only publishable diagram source (D1, R10.3).
RULE_PARSE_ERROR = "parse-error"
RULE_EDGE_ENDPOINT = "edge-endpoint"
RULE_SOURCE_FORMAT = "source-format"
# provider-diagram-conventions 1.10.0 (Part A / Requirement 1).
#   edge-bidirectional — a double-headed arrow (both a non-``none`` startArrow
#                        and a non-``none`` endArrow); WARNING, both classes.
RULE_EDGE_BIDIRECTIONAL = "edge-bidirectional"
# provider-diagram-conventions 1.10.0 (Part B / Requirement 2).
#   node-label-length — a service-node label longer than the word / char cap;
#                       WARNING, both classes. Legend/Flow/title/callout text
#                       cells are not node labels and are exempt.
RULE_NODE_LABEL_LENGTH = "node-label-length"
# provider-diagram-conventions 1.10.0 (Part C / Requirement 3).
#   ip-range — on-diagram text in a Network_Diagram carries a Public_IP_Literal
#              (a routable public IP that is neither a Documentation_Range nor
#              private); WARNING. Only a Network_Diagram is evaluated.
RULE_IP_RANGE = "ip-range"

# edge-hygiene 1.10.5 (Feature B). Three edge-legibility rules plus a structural
# integrity cross-check adapted from the awesome-copilot draw.io validator.
#   marker-collision     — two edge flow-markers render closer than the merge
#                          threshold (they overprint into one number), or
#                          (1.10.7 D37) a marker sits within one grid step of a
#                          different edge's line (reason marker-on-edge-<id>);
#                          WARNING.
#   edge-crossing-excess — the diagram's edge-crossing count exceeds a
#                          per-diagram cap proportional to the edge count;
#                          WARNING.
#   detour-hook          — an edge's routed length far exceeds the manhattan
#                          distance between its contacts (it loops out and
#                          back); WARNING.
#   structural-integrity — an edge endpoint resolves to no placeable box, or a
#                          node carries no geometry; WARNING. (Duplicate ids and
#                          parent cycles are caught earlier — see the check.)
RULE_MARKER_COLLISION = "marker-collision"
RULE_EDGE_CROSSING_EXCESS = "edge-crossing-excess"
RULE_DETOUR_HOOK = "detour-hook"
RULE_STRUCTURAL_INTEGRITY = "structural-integrity"
RULE_CONTAINER_STYLE_UNRECOGNISED = "container-style-unrecognised"
# 1.22.0 (FB-41/57/63): opt-in node and container markers (``Node.markers`` /
# ``Boundary.markers``): over-long text, a duplicate of another marker or of an
# edge's numeric marker, or a marker no Flow / Legend line explains; WARNING.
RULE_NODE_MARKER = "node-marker"
# 1.22.0 (FB-07/25/85/115): an opt-in edge mode (pull / return / loop) or the dotted
# control style with no Legend line naming it; WARNING.
RULE_EDGE_MODE_LEGEND = "edge-mode-legend"

# deterministic-engine 1.10.6. Three routing rules the engine now minimises as
# part of its scored objective, published as advisory WARNINGs so a HAND-authored
# diagram is held to the same standard the engine already meets:
#   edge-escapes-container — a route between two nodes of one container leaves
#                            that container (into the region/account gap or the
#                            right margin); WARNING.
#   edge-crosses-legend    — a route runs through, or along within one grid step
#                            of, a Flow / Legend box; WARNING. (edge-routing
#                            always described this but never read the text boxes.)
#   edge-jog               — an edge between two DIRECTLY FACING nodes (next on
#                            the row, or directly below) is drawn with a jog
#                            instead of one straight segment; WARNING.
RULE_EDGE_ESCAPES_CONTAINER = "edge-escapes-container"
RULE_EDGE_CROSSES_LEGEND = "edge-crosses-legend"
RULE_EDGE_JOG = "edge-jog"

# hotfix 1.10.7. Gates for the defects the 1.10.0 quick run shipped:
#   container-style        — a Boundary / Network Boundary drawn off the colour
#                            its provider declares in containers.*.style (the
#                            black AWS account); ERROR, both classes.
#   marker-label-collision — a numbered flow-marker drawn on a node caption;
#                            WARNING, both classes.
RULE_CONTAINER_STYLE = "container-style"
RULE_MARKER_LABEL_COLLISION = "marker-label-collision"
# FEAT-001 (E). The container-border sibling of marker-label-collision (node
# caption) and marker-on-icon (node glyph):
#   marker-on-container-border — a numbered flow-marker whose rendered anchor
#                                lies within one grid step of a Boundary
#                                container border; WARNING, both classes.
#                                Lint-only (NOT in rule_violations / the solver
#                                oracle), like the other marker-* rules.
RULE_MARKER_ON_CONTAINER_BORDER = "marker-on-container-border"
# 1.13.0 phase 3 item 16. The caption sibling of marker-on-container-border
# (box border), marker-label-collision (node caption) and marker-on-icon (node
# glyph):
#   marker-on-container-caption — a numbered flow-marker whose rendered anchor
#                                 falls inside a Boundary container's left-
#                                 aligned caption text; WARNING, ERROR on a
#                                 network / component / flow diagram. Lint-only.
RULE_MARKER_ON_CONTAINER_CAPTION = "marker-on-container-caption"
# 1.10.12 WS3 (C7). A crossing a single legal face swap removes:
#   edge-crossing-avoidable — one edge re-routed onto another legal exit/entry
#                             face pair (exit right/bottom, entry left/top)
#                             lowers the crossing count without adding a
#                             routing finding (``crossing_repair.avoidable_crossings``,
#                             the same test the engine's repair pass and the
#                             ``Xav`` metric use); WARNING, both classes.
RULE_EDGE_CROSSING_AVOIDABLE = "edge-crossing-avoidable"
# 1.26.0. A pair of edges whose routes cross two or more times (WARNING).
RULE_EDGE_PAIR_DOUBLE_CROSS = "edge-pair-double-cross"
# 1.10.12 WS5 (C2, C3). Dropped steps and disconnected islands:
#   flow-step-undrawn — a numbered ``Flow`` step no edge carries as its marker,
#                       unless the line says ``(not drawn)``; WARNING, both
#                       classes.
#   graph-islands     — a landscape whose connected nodes split into more than
#                       one connected component; WARNING, landscape only.
RULE_FLOW_STEP_UNDRAWN = "flow-step-undrawn"
RULE_GRAPH_ISLANDS = "graph-islands"
# 1.10.12 WS6 (C4, C8). Container geometry:
#   container-caption-overflow — a container caption wider than its box;
#                                WARNING, ERROR when the overflowing text
#                                prints over a node icon or caption.
#   sibling-size-uniformity    — aligned sibling containers holding the same
#                                number of slots differ in width / height;
#                                WARNING, both classes.
RULE_CONTAINER_CAPTION_OVERFLOW = "container-caption-overflow"
RULE_SIBLING_SIZE_UNIFORMITY = "sibling-size-uniformity"
# 1.25.1: a container or group border passing through another box's caption.
RULE_CONTAINER_CAPTION_STRUCK = "container-caption-struck"
RULE_CONTAINER_CAPTION_EMPTY = "container-caption-empty"
# 1.10.12 WS8 (C5). Two unrelated edges that read as one line:
#   collinear-edges — two unrelated edges whose parallel legs sit under two
#                     grid steps apart with overlapping extents (the one-line
#                     illusion, ``geometry.collinear_edge_pairs``); WARNING,
#                     both classes. offenders = the two edge ids.
RULE_COLLINEAR_EDGES = "collinear-edges"
# 1.10.12 WS11 (C10). The Legend lists a boundary that is not drawn:
#   legend-boundary-coverage — a Legend ``Outer boundary`` / ``Inner boundary``
#                              line names a stack / network boundary that is not
#                              on the canvas (an account-only context diagram
#                              that still lists an inner boundary — SEP 01/04);
#                              WARNING, both classes. offenders = the offending
#                              legend line(s). The mirror of ``legend-present``:
#                              that checks the Legend exists, this checks it does
#                              not describe a boundary the reader cannot find.
RULE_LEGEND_BOUNDARY_COVERAGE = "legend-boundary-coverage"
# 1.11.0 WS7 (access diagram type, Requirement 7 AC3):
#   access-aggregation — an access diagram whose un-aggregated node count
#                        exceeds the access profile's node_cap (the diagram was
#                        not collapsed into a small principal→policy→resource
#                        graph); WARNING for flow, ERROR for landscape. Only an
#                        access diagram (TypeProfile.lint_profile == "access")
#                        is evaluated; every other diagram is byte-inert.
RULE_TEXT_CONTRAST = "text-contrast"
RULE_LINE_CONTRAST = "line-contrast"
RULE_COMPANION_ELEMENTS = "companion-elements"
RULE_NODE_NAMING = "node-naming"
RULE_COLOUR_BLIND = "colour-blind"
RULE_EDGE_PROTOCOL = "edge-protocol"
RULE_EDGE_BENDS = "edge-bends"
RULE_BACK_EDGES = "back-edges"
RULE_STALE_DIAGRAM = "stale-diagram"
RULE_ACCESS_AGGREGATION = "access-aggregation"
# 1.11.0 WS8 (dataflow diagram type, Requirement 8 AC3):
#   data-classification — a dataflow diagram names a data store flagged as PII
#                         (pii/personal/gdpr/…) with no classification marker
#                         (encrypted/classified/…); WARNING flow / ERROR
#                         landscape. Only a dataflow diagram
#                         (TypeProfile.lint_profile == "dataflow") is evaluated.
RULE_DATA_CLASSIFICATION = "data-classification"

# ``RULE_SEVERITIES`` and ``CLASS_ESCALATIONS`` are DERIVED from the ``RULES``
# registry (defined near the end of this module, once every predicate exists) —
# see ``_derive_severities``. The registry is the single source of truth for a
# rule's default severity, its ``landscape`` escalation, and its
# ``reason_escalations`` (task 10.1 / R10.1), so the ``diagram-lint.md`` rule
# table and the runtime severities can be checked against one another.

# Maximum node count for a single diagram (Requirement 1 AC4 / 7 AC4).
MAX_NODES = 12

# Landscape (as-built / inventory) node-count thresholds (v1.3.0). A landscape
# diagram relaxes the flow 12-node cap because its job is completeness on one
# canvas; readability is instead enforced by the geometry rules (container
# padding raised to ERROR, edge routing, node overlap) and the summary
# cross-link contract.
LANDSCAPE_NODE_WARN = 30
LANDSCAPE_NODE_ERROR = 50

# Minimum on-diagram font size, in px. AWS diagram conventions require a >= 12px
# floor for text readability/accessibility (diagram-standards.md "Accessibility &
# Contrast"). Any diagram text below this trips the advisory ``min-font-size``
# rule. Mirrors ``rule_engine.diagram_layout.MIN_FONT_SIZE``.
MIN_FONT_SIZE = 12

# Matches every ``fontSize=<n>`` occurrence in a draw.io style string.
_FONT_SIZE_RE = re.compile(r"fontSize=([0-9]+)")

# Node-label length caps (provider-diagram-conventions 1.10.0, Part B / R2 AC1).
# A service-node label exceeding EITHER cap trips ``node-label-length``: node
# labels stay short (the service name); explanatory prose belongs in a callout
# (``overlay=callout``), not in the icon label. AWS diagram guidance: "do not
# embed explanatory text into images; use short labels; use callouts".
LABEL_WORD_CAP = 4
LABEL_CHAR_CAP = 40

# Documentation IP ranges (provider-diagram-conventions 1.10.0, Part C / R3).
# These are the ranges reserved for documentation and examples: the IPv4
# TEST-NET blocks (RFC5737) and the IPv6 documentation prefix (RFC3849). An
# on-diagram address in one of these — or in a private range — is never a
# ``ip-range`` finding; only a routable *public* literal in a Network_Diagram is.
# IPv6 must be written per RFC5952 (lowercase, compressed) in on-diagram text.
DOCUMENTATION_RANGES = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "192.0.2.0/24",  # RFC5737 TEST-NET-1
        "198.51.100.0/24",  # RFC5737 TEST-NET-2
        "203.0.113.0/24",  # RFC5737 TEST-NET-3
        "2001:db8::/32",  # RFC3849 documentation prefix
    )
)

# Shared-address / carrier-grade-NAT ranges that ``ipaddress.is_private`` does
# not classify as private on every stdlib version: RFC6598 (100.64.0.0/10) and
# RFC6815 (the benchmarking range 198.18.0.0/15). Treated as non-public so a
# lab/benchmark address in a diagram is not flagged.
_EXTRA_NONPUBLIC_RANGES = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "100.64.0.0/10",  # RFC6598 shared address space (CGNAT)
        "198.18.0.0/15",  # RFC6815 / RFC2544 benchmarking range
    )
)

# Diagram types (companion ``diagram_type``) that, alongside a ``landscape``
# class, make a diagram a Network_Diagram for the ``ip-range`` rule (R3.3).
_NETWORK_DIAGRAM_TYPES = frozenset({"network", "infrastructure", "deployment"})

# 1.11.0 WS4: the C4 diagram types render NEUTRAL boxes (no provider icon) under
# ``style=c4`` — C4 is implementation-agnostic. The provider-icon rules
# (``icon-resolved``, ``container-style``) are therefore suppressed for them:
# there is no provider glyph to resolve and no provider container colour to
# match. Any other type is unaffected (byte-inert).
_C4_DIAGRAM_TYPES = frozenset({"c4-context", "c4-container"})


#: C4-like diagram types, where every service-to-service line names its technology
#: (c4model.com: "relationships between containers ... technology/protocol labelled").
_C4_LIKE_TYPES = _C4_DIAGRAM_TYPES | frozenset({"context", "container", "component"})


def _is_c4_diagram(a: Artifact) -> bool:
    """True when ``a`` is a C4 diagram (``c4-context`` / ``c4-container``).

    C4 boxes are neutral (no provider icon), so the provider-icon lint rules do
    not apply. Recognised from the companion ``diagram_type``; a type outside the
    C4 set returns False and leaves every rule exactly as before."""
    return (a.diagram_type or "").strip().lower() in _C4_DIAGRAM_TYPES


# Conservative IPv4 / IPv6 literal matcher used to pull candidate addresses out
# of on-diagram text. A match that does not parse under ``ipaddress`` is ignored
# (never a finding), so prose that merely looks address-like is not mis-flagged.
_IP_CANDIDATE_RE = re.compile(
    r"(?<![\w.])"  # not preceded by a word char or dot
    r"(?:"
    r"\d{1,3}(?:\.\d{1,3}){3}"  # dotted-quad IPv4
    r"|"
    r"(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}"  # colon-hex IPv6
    r")"
    r"(?![\w.])"  # not followed by a word char or dot
)

# Allowed unquoted character set for a node name (Requirement 1 AC6 / 7 AC6).
_UNQUOTED_NODE_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# Diagram types for which Mermaid is permitted (Requirement 1 AC2 / 7 AC13).
_MERMAID_ALLOWED_TYPES = frozenset({"sequence", "flow", "state"})

# The twelve required frontmatter keys (kb-frontmatter.md / Requirement 8 AC1).
REQUIRED_FRONTMATTER_KEYS = (
    "id",
    "title",
    "kb_namespace",
    "section",
    "category",
    "status",
    "updated",
    "owner",
    "author",
    "next_review_date",
    "tags",
    "related_docs",
)

# ISO 8601 calendar date (YYYY-MM-DD) as used in title cells (Requirement 5 AC9).
_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

# Version identifier vN, where N is a positive integer (Requirement 5 AC9).
_VERSION_RE = re.compile(r"\bv[1-9][0-9]*\b")


# ---------------------------------------------------------------------------
# Artifact input model
# ---------------------------------------------------------------------------


@dataclass
class Edge:
    """A diagram edge. ``label`` must be a non-empty string to satisfy
    ``edge-label`` (Requirement 1 AC7 / 7 AC5)."""

    source: str = ""
    target: str = ""
    label: str | None = None
    #: The draw.io cell id (1.13.0): the offender ``edge-label`` names.
    id: str = ""


@dataclass
class Artifact:
    """Neutral input model for the Linter.

    A single ``Artifact`` can represent a diagram, a Markdown document, or a
    snapshot file. Fields that do not apply to an artifact's ``kind`` are simply
    left at their defaults; each rule only inspects the fields relevant to the
    condition it checks, and skips artifacts of the wrong kind.

    Attributes
    ----------
    kind:
        One of ``"diagram"``, ``"document"``, or ``"snapshot"``.
    path:
        Optional artifact path, used for reporting and for the companion-doc
        pairing check.

    Diagram fields
    --------------
    node_names:
        The names of the diagram's nodes. ``node-count`` counts these and
        ``node-quote`` inspects each for unquoted special characters.
    edges:
        The diagram's edges; ``edge-label`` requires each to carry a non-empty
        label.
    has_legend:
        Whether the diagram includes a Legend block (``legend-present``).
    icons:
        Icon descriptors for the diagram. Each may be a mapping with a
        ``resolved`` boolean / ``placeholder`` boolean, or a plain string
        (a bare ``"placeholder"`` string is treated as unresolved).
    title_cell:
        The diagram title-cell text; ``title-versioned`` requires both a
        version identifier and an ISO 8601 date.
    source_format:
        ``"plantuml"`` or ``"mermaid"``; ``mermaid-type`` fires when Mermaid is
        used for a diagram type outside sequence/flow/state.
    diagram_type:
        e.g. ``"sequence"``, ``"flow"``, ``"state"``, ``"c4"``, ``"component"``.
    is_drawio:
        Whether this diagram is authored as a ``.drawio`` source file.
    has_companion_doc:
        Whether a matching ``.diagram.md`` companion exists for a ``.drawio``
        source (``companion-doc``).

    Document fields
    ---------------
    frontmatter:
        The parsed YAML frontmatter mapping; ``frontmatter`` fires when any
        required key is absent or empty.
    is_markdown:
        Whether this artifact is a Markdown document (frontmatter applies).

    Snapshot fields
    ---------------
    is_snapshot_file:
        Whether this artifact is a snapshot file (secret-safety applies).
    contains_secret:
        Explicit flag that the snapshot file contains a secret value, key
        material, or SecureString value.
    content:
        Optional raw snapshot content, scanned heuristically for secrets when
        ``contains_secret`` is not set.
    """

    kind: str = "diagram"
    path: str | None = None

    # Diagram
    node_names: Sequence[str] = field(default_factory=list)
    edges: Sequence[Edge] = field(default_factory=list)
    has_legend: bool = True
    icons: Sequence[Any] = field(default_factory=list)
    # honest-gates 1.7.0 (task 10.4 / R4.5): the manifest-resolvable icon
    # references the CLI extracts from the parsed page — ``resIcon`` / ``grIcon``
    # (aws4), ``azure2`` and ``oci-slug`` / ``oci-glyph`` refs. ``icon-resolved``
    # resolves each against the committed manifests (``aws4-icons.json``,
    # ``azure2-shapes.json``, ``oci-stencil-digests.json``) via
    # ``icon_refs.resolve`` and emits an ERROR (with the offending cell id) for an
    # unknown id — a guessed/typo stencil id renders as an empty box. File-path
    # (``image``) refs are left to the Icon_Verifier (assets may be absent at lint
    # time), and a ``skipped`` status (a manifest not present) never blocks. Each
    # entry is a ``rule_engine.icon_refs.IconRef``; empty for a programmatic
    # artifact, so this half of the rule then no-ops.
    icon_refs: Sequence[Any] = field(default_factory=list)
    # Font sizes (px) of the diagram's text-bearing cells, harvested from the
    # draw.io ``fontSize=<n>`` style tokens. ``min-font-size`` flags any below
    # ``MIN_FONT_SIZE``. Empty means "not parsed" and the rule is skipped.
    font_sizes: Sequence[int] = field(default_factory=list)
    # Optional parsed geometry (rule_engine.geometry.DiagramGeometry). When the
    # CLI parses a .drawio file it attaches this so the geometry-aware rules
    # (grid-alignment, container-padding, edge-routing, node-overlap) can run.
    # Left None for programmatic artifacts; those rules then no-op.
    geometry: Any = None
    title_cell: str | None = None
    source_format: str = "plantuml"
    diagram_type: str | None = None
    is_drawio: bool = False
    has_companion_doc: bool = True

    # Diagram class (v1.3.0). ``"flow"`` (default) keeps the 12-node cap and all
    # legacy rules unchanged. ``"landscape"`` is an as-built / inventory diagram:
    # relaxed node-count (WARNING>30, ERROR>50), container-padding raised to
    # ERROR, and a required cross-link to a <=12-node flow summary.
    diagram_class: str = "flow"
    # Cross-link contract. A landscape declares ``summary_of`` (path/stem of its
    # flow summary); a flow may declare ``detailed_view`` (path/stem of its
    # landscape). Parsed from the companion .diagram.md frontmatter by the CLI.
    summary_of: str | None = None
    # ``True`` / ``False`` once ``summary_of`` was looked up next to the diagram
    # file; ``None`` = not checked (no path known), which keeps programmatic
    # Artifacts unchanged.
    summary_of_resolved: bool | None = None
    # A ``diagram_class`` value that is neither flow nor landscape (it is read
    # as flow); reported by ``unknown-diagram-class``.
    unknown_diagram_class: str | None = None
    # ``diagram_class: slide`` (1.20.0): the validated ``slide:`` block and its
    # validation errors. ``None`` for every other class.
    slide: SlideSpec | None = None
    slide_errors: Sequence[str] = ()
    # Companion ``facts:`` block (1.24.0): the valid rows (``callout_facts.Fact``) and the
    # reasons rows were dropped. Empty without a block.
    facts: Sequence[Any] = ()
    facts_errors: Sequence[str] = ()
    detailed_view: str | None = None
    # Overlay vocabulary (findings/state). When the diagram carries double-encoded
    # overlay markers, ``overlay_markers`` lists them and ``legend_overlay_terms``
    # lists the terms the Legend documents; overlay-legend-coverage fires when a
    # marker is not covered by the legend.
    overlay_markers: Sequence[str] = field(default_factory=list)
    legend_overlay_terms: Sequence[str] = field(default_factory=list)
    # emphasis vocabulary (1.20.0): the ``emphasis=<term>`` values the cells
    # carry and the terms the Legend documents (token or ``emphasislabel``).
    emphasis_markers: Sequence[str] = field(default_factory=list)
    legend_emphasis_terms: Sequence[str] = field(default_factory=list)
    # overlay-rendered (1.14.0, RE-FB-001). ``legend_declared_overlays``: the
    # shaped overlay terms the Legend DEFINES (``<term> = …`` / ``… = <term>``);
    # ``unrendered_overlays``: node ids carrying a shaped overlay term with no
    # ``overlayring-<id>`` cell. None means "not parsed" (skip).
    legend_declared_overlays: Sequence[str] | None = None
    unrendered_overlays: Sequence[str] | None = None
    # indistinguishable-role-glyphs (1.14.0, RE-FB-002): one entry per glyph
    # family where two or more different roles draw without a role badge.
    indistinguishable_roles: Sequence[str] | None = None
    # icon-honesty (1.22.0): ``<cell id>:<code>`` per node whose icon is a generic
    # fallback or belongs to another vendor than its label. Empty = nothing to flag.
    icon_honesty: Sequence[str] = field(default_factory=list)
    # Text-box padding (v1.3.x). ``text_padding_offenders`` lists the styles of
    # any ``text;`` cell missing uniform inner padding (spacing* tokens); a
    # non-empty list trips ``text-padding``. None means "not parsed" (skip).
    text_padding_offenders: Sequence[str] | None = None
    # Numbered Flow legend (v1.6.0). The rendered lines of the ``Flow`` text cell
    # (first line exactly ``Flow``), used by ``flow-legend`` to verify every
    # numeric edge marker has a matching ``N. <description>`` line. ``None``
    # means "not parsed" (e.g. a programmatic artifact) and the rule is skipped;
    # an empty list means the diagram has no Flow cell at all.
    flow_legend_lines: Sequence[str] | None = None
    # Where ``flow_legend_lines`` came from (1.13.0): ``"canvas"`` (an on-canvas
    # Flow cell), ``"companion"`` (the companion ``## Flow`` section or a
    # sibling ``.flow.md``, read for ``flow_steps='document'``) or ``"missing"``
    # (no Flow cell and no companion steps). ``None``: not parsed.
    flow_source: str | None = None

    # ``container-style-unrecognised`` (1.22.0): ids of vertices that are not
    # classified as a container but own labelled child vertices by ``parent=``.
    # ``None``: not parsed.
    unrecognised_containers: Sequence[str] | None = None

    # ``node-marker`` (1.22.0): ``(cell id, text)`` per marker disc on a node or
    # a container (``Node.markers`` / ``Boundary.markers``). ``None``: not parsed.
    node_markers: Sequence[tuple[str, str]] | None = None

    # ``edge-mode-legend`` (1.22.0): the distinct edge mode terms (``pull`` /
    # ``return`` / ``loop``) and ``control`` the edges carry. ``None``: not parsed.
    edge_mode_terms: Sequence[str] | None = None

    # Per-cell style data for ``text-contrast`` / ``line-contrast`` (1.15.0):
    # ``{"id", "edge", "label", "style"}`` per cell. ``None``: not parsed.
    style_cells: Sequence[Mapping[str, Any]] | None = None

    # ``colour-blind`` (1.16.0): ``{"id", "kind", "label", "style"}`` per edge,
    # overlay ring and overlay-marked box. ``None``: not parsed.
    cvd_cells: Sequence[Mapping[str, Any]] | None = None

    # ``stale-diagram`` (1.16.0): the companion ``next_review_date`` and the
    # injected clock, both ``YYYY-MM-DD``. ``today`` is set at the CLI edge (or
    # by a test); the rule never reads the wall clock, and ``None`` means no
    # clock was injected, so nothing is stale.
    review_date: str | None = None
    today: str | None = None

    # Nodes as ``(cell id, label, parent id)`` and the companion body text, for
    # ``companion-elements`` and ``node-naming`` (1.15.0). ``None``: not parsed.
    node_cells: Sequence[tuple[str, str, str]] | None = None
    companion_text: str | None = None

    # Marker numbers the companion prose cites (``(10)``, ``marker 7``, ...),
    # for ``companion-marker-ref`` (1.13.0 phase 3). ``None``: not parsed.
    companion_cited_markers: Sequence[int] | None = None

    # Document
    frontmatter: Mapping[str, Any] | None = None
    is_markdown: bool = False

    # Snapshot
    is_snapshot_file: bool = False
    contains_secret: bool = False
    content: str | None = None

    # honest-gates 1.7.0 (task 9.3): fields the parsed-model CLI populates. A
    # multi-page ``.drawio`` yields one Artifact per page; ``page`` names it and
    # ``label`` is ``<file>#<page>`` for a multi-page file (plain ``<file>`` for a
    # single page), which the Lint_CLI prints (R1.3, R1.13).
    page: str | None = None
    label: str | None = None
    # Parse failures (R1.8): a ``DrawioParseError`` or a geometry exception makes
    # the CLI hand back an Artifact carrying the machine-readable cause string(s)
    # here. The ``parse-error`` rule (task 10.2) fires on a non-empty list; every
    # other rule is skipped for such an artifact.
    parse_errors: Sequence[str] = field(default_factory=list)
    # The model grid step (``mxGraphModel@gridSize``, else 10), carried through
    # from the parsed Page (R1.7).
    grid_size: int = 10
    # The rendered lines of the structurally-detected Legend cell (a text cell
    # whose first non-empty line, casefolded, is ``legend``). Used by the
    # structural legend/overlay checks (R1.11, R1.12). None means "not parsed".
    legend_lines: Sequence[str] | None = None
    # Per-edge endpoint status (R1.10): one string per edge naming a broken
    # endpoint (``missing-source``, ``missing-target``, ``dangling-source:<id>``,
    # ``dangling-target:<id>``). The ``edge-endpoint`` rule (task 10.2) reports
    # these; an edge with both endpoints resolved contributes nothing.
    edge_endpoints: Sequence[str] = field(default_factory=list)
    # True when the artifact lives inside an ``inventory-*`` snapshot folder, so
    # ``secret-safety`` applies to its text regardless of kind (R3.5, discovery
    # is task 9.4).
    in_snapshot: bool = False
    # The raw UTF-8 text of a non-diagram snapshot/document artifact, scanned by
    # ``secret-safety`` (task 10.3). None for a diagram.
    text: str | None = None
    # True when a Markdown document is a generated KB document the structural
    # KB checks apply to (design §4 / R2.8). The CLI sets this from
    # ``cli._is_kb_document(path)``: a companion / versioned KB document is
    # ``is_kb=True`` (frontmatter *and* structure are validated), while a
    # snapshot ``00-MANIFEST.md`` is ``is_kb=False`` (D5 — it is scanned only for
    # secrets, as an in-snapshot text file). Programmatic ``Artifact(frontmatter=…)``
    # callers leave it False, so only the frontmatter checks run for them.
    is_kb: bool = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ARTIFACT_FIELDS = set(Artifact.__dataclass_fields__)


def _coerce_artifact(artifact: Any) -> Artifact:
    """Accept either an :class:`Artifact` or a plain mapping (dict)."""
    if isinstance(artifact, Artifact):
        return artifact
    if isinstance(artifact, Mapping):
        data = {k: v for k, v in artifact.items() if k in _ARTIFACT_FIELDS}
        edges = data.get("edges")
        if edges is not None:
            data["edges"] = [
                e
                if isinstance(e, Edge)
                else Edge(**dict(e.items()))
                if isinstance(e, Mapping)
                else e
                for e in edges
            ]
        return Artifact(**data)
    raise TypeError(
        f"artifact must be an Artifact instance or a mapping, got {type(artifact).__name__}"
    )


def _is_diagram(a: Artifact) -> bool:
    return a.kind == "diagram"


def _is_document(a: Artifact) -> bool:
    return a.kind == "document" or a.is_markdown


def _is_snapshot(a: Artifact) -> bool:
    return a.kind == "snapshot" or a.is_snapshot_file


def _icon_is_unresolved(icon: Any) -> bool:
    """Return True when an icon descriptor is an unresolved placeholder."""
    if isinstance(icon, Mapping):
        if icon.get("placeholder") is True:
            return True
        if "resolved" in icon:
            return not bool(icon.get("resolved"))
        # A descriptor with an empty/absent style string is unresolved.
        style = icon.get("style") or icon.get("style_string")
        return not style
    if isinstance(icon, str):
        return icon.strip().lower() in {"", "placeholder", "unresolved"}
    # An icon of None is unresolved; anything else is treated as resolved.
    return icon is None


# ---------------------------------------------------------------------------
# Individual rule checks — each returns True when its finding condition holds
# ---------------------------------------------------------------------------


def _check_node_count(a: Artifact):
    """node-count: too many nodes for the diagram class (bool | Severity).

    ``flow`` (default): more than ``MAX_NODES`` (12) is an ERROR, unchanged from
    pre-1.3.0. ``landscape``: relaxed cap — more than ``LANDSCAPE_NODE_ERROR``
    (50) is an ERROR, more than ``LANDSCAPE_NODE_WARN`` (30) is a WARNING,
    otherwise the rule does not fire. Returning an explicit :class:`Severity`
    lets one rule carry class-dependent severity through the aggregator.
    """
    if not _is_diagram(a):
        return False
    n = len(a.node_names)
    cls = (a.diagram_class or DIAGRAM_CLASS_FLOW).lower()
    if cls == DIAGRAM_CLASS_TOPOLOGY:
        return Severity.ERROR if n > TOPOLOGY_NODE_CAP else False
    if cls in (DIAGRAM_CLASS_LANDSCAPE, DIAGRAM_CLASS_COMPARISON):
        if n > LANDSCAPE_NODE_ERROR:
            return Severity.ERROR
        if n > LANDSCAPE_NODE_WARN:
            return Severity.WARNING
        return False
    return Severity.ERROR if n > MAX_NODES else False


def _check_edge_label(a: Artifact):
    """edge-label: a diagram edge has no non-empty label (WARNING).

    1.13.0: returns a :class:`RuleHit` naming every unlabelled edge (its cell
    id, else ``<source>-><target>``) with reason ``empty-label:<n>``, rather
    than a bare ``True`` that told the author nothing about which edge.
    """
    if not _is_diagram(a):
        return False
    offenders: list[str] = []
    for edge in a.edges:
        get = edge.get if isinstance(edge, Mapping) else (lambda k, _e=edge: getattr(_e, k, None))
        label = get("label")
        if label is None or str(label).strip() == "":
            ident = str(get("id") or "")
            if not ident:
                ident = f"{get('source') or ''}->{get('target') or ''}"
            offenders.append(ident)
    if not offenders:
        return False
    offenders = sorted(set(offenders))
    return RuleHit(offenders=tuple(offenders), reason=f"empty-label:{len(offenders)}")


def _check_node_quote(a: Artifact) -> bool:
    """node-quote: a special-character node name is not double-quoted (ERROR).

    The rule originates in PlantUML/Mermaid, where a node *identifier* that
    contains a space or punctuation must be double-quoted or the source does
    not parse. In a **draw.io** cell, by contrast, the ``value`` this reads is
    the node's **display label** — free text rendered on the canvas — not an
    identifier, and adding literal double quotes to satisfy the rule makes the
    quotes show up in the drawing (the "IAM user sep" -> "IAM-user-sep"
    workaround an author was forced into). draw.io is the only publishable
    source (D1), so a draw.io label is always a valid display string; the rule
    therefore applies only to non-draw.io sources (``.puml`` / ``.mmd``), where
    quoting genuinely governs parsing (v1.9.3).
    """
    if not _is_diagram(a):
        return False
    # draw.io labels are display text, not identifiers — never a node-quote
    # defect. Keep the check for PlantUML/Mermaid identifier sources.
    if a.is_drawio:
        return False
    for name in a.node_names:
        if name is None:
            continue
        text = str(name)
        # Already double-quoted names are compliant regardless of contents.
        if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
            continue
        if not _UNQUOTED_NODE_RE.match(text):
            return True
    return False


def _check_legend_present(a: Artifact) -> bool:
    """legend-present: a diagram has no Legend (ERROR).

    Structural in 1.7.0 (R1.11): the CLI sets ``has_legend`` from the parsed
    model — true only when a *text cell* whose first non-empty line, casefolded,
    is ``legend`` exists (its lines are captured in ``legend_lines``). A stray
    occurrence of the word ``legend`` in an id or a note no longer satisfies the
    rule. The predicate simply reads that structural flag, so it stays correct
    for both the parsed CLI path and programmatic callers that set ``has_legend``
    directly.
    """
    return _is_diagram(a) and not a.has_legend


def _check_legend_boundary_coverage(a: Artifact):
    """legend-boundary-coverage: the Legend names a boundary not drawn (WARNING).

    WS11 (C10): the Mandatory Legend Block lists the outer/inner boundary only
    when that boundary is on the canvas (``diagram_layout.legend_lines_for``). A
    Legend that lists ``Inner boundary = Network Boundary …`` on an account-only
    diagram (no nested network boundary) describes something the reader cannot
    find. The drawn boundaries are read structurally from the parsed container
    nesting (``geometry.check_legend_boundary_coverage``), so the rule is
    provider-neutral and needs no mapping.
    """
    if not _is_diagram(a) or not a.legend_lines:
        return False
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo
    from rule_engine import icon_resolver

    # 1.13.0 phase 3 item 17 (F5): also flag a Legend naming Region / AZ / Subnet
    # that is not drawn. Precision-first: classify the drawn container kinds from
    # the provider mapping (the same recognition container-style uses); only when
    # that classification is available do we judge the named-level lines. A C4 /
    # unrecognised-style diagram leaves drawn_kinds = None and only the
    # structural outer/inner check runs (unchanged).
    drawn_kinds = None
    if not _is_c4_diagram(a) and getattr(geo, "container_styles", None):
        providers = _container_style_providers(a)
        mappings: dict[str, Mapping[str, Any]] = {}
        for provider in providers:
            try:
                mappings[provider] = icon_resolver.load_mapping(provider).get("containers") or {}
            except icon_resolver.IconResolverError:
                continue
        if mappings:
            kinds: set = set()
            for style in geo.container_styles.values():
                kinds |= _geo.classify_container_kinds(style, providers, mappings)
            drawn_kinds = kinds
    offenders = _geo.check_legend_boundary_coverage(geo, a.legend_lines, drawn_kinds)
    if not offenders:
        return False
    return RuleHit(offenders=tuple(offenders), reason="legend-names-undrawn-boundary")


def _check_companion_doc(a: Artifact) -> bool:
    """companion-doc: a `.drawio` file has no matching `.diagram.md` (ERROR)."""
    if not _is_diagram(a):
        return False
    if not a.is_drawio:
        return False
    return not a.has_companion_doc


#: Required keys whose value is a list that may legitimately be EMPTY.
#: kb-frontmatter bounds ``related_docs`` at 0–20 entries ("empty list
#: allowed"); every other required key must hold a non-empty value. Before
#: 1.6.1 the generic empty-collection test below flagged ``related_docs: []`` as
#: a CRITICAL "missing key", so a document that simply had no related documents
#: was blocked from publication — and callers (contract._frontmatter_dict)
#: worked around it by inventing a related-doc id.
_EMPTY_LIST_ALLOWED_KEYS = frozenset({"related_docs"})


def _violation_hit(violation: _kb_validator.KbViolation) -> RuleHit:
    """Turn one :class:`kb_validator.KbViolation` into a CRITICAL ``RuleHit``.

    ``reason`` is the machine-readable constraint (``status-enum``,
    ``date-format``, ``section-length``, …); the offender is the key or section
    the violation names, else the constraint itself, so every finding names what
    it is about (kb-frontmatter AC 8.9 / AC 8.10, R2.7).
    """
    offender = violation.key if violation.key else violation.constraint
    return RuleHit(offenders=(offender,), reason=violation.constraint)


def _check_frontmatter(a: Artifact):
    """frontmatter: a KB document breaks the ``kb-frontmatter.md`` contract (CRITICAL).

    honest-gates 1.7.0 (task 10.3 / R2): the whole contract is delegated to
    :mod:`rule_engine.kb_validator`, so a document with ``status: bogus`` or the
    impossible date ``2026-02-30`` is rejected, not merely a document with an
    absent key. The rule returns **one CRITICAL** :class:`RuleHit` **per**
    :class:`~rule_engine.kb_validator.KbViolation`, each carrying the constraint
    as its ``reason`` and the offending key/section as its offender.

    The **frontmatter** checks (the twelve keys, the ``status`` enum, the date
    format, the list bounds) run for every Markdown document **except an
    in-snapshot manifest** — a ``00-MANIFEST.md`` (or other in-snapshot Markdown
    that is not a KB document) is excluded from the KB rule entirely under D5
    (R2.8) and scanned only for secrets. The **structural** checks (length, the
    four required sections, the H1 count, list depth, table width, the
    Anti-patterns section) run **only for a KB document** (``a.is_kb``), and a
    programmatic ``Artifact(frontmatter=…)`` caller (``is_kb`` False, no
    ``text``) gets only the frontmatter checks.

    When the artifact carries its raw ``text``, the validator sees the real
    document (so the ``yaml-parse`` case — a frontmatter block that is not valid
    YAML — is a finding rather than a lenient fallback, R2.5); a programmatic
    artifact with only a ``frontmatter`` mapping is validated as that mapping.
    """
    if not _is_document(a):
        return False

    # D5 (R2.8): a snapshot ``00-MANIFEST.md`` — and any other in-snapshot
    # Markdown that is not a generated KB document — is *excluded from the KB
    # rule entirely*, not merely from its structural half. The Collector's table
    # manifest is owned by ``snapshot_gate``; the Linter runs only
    # ``secret-safety`` on it (design §2 — "the Lint_CLI no longer applies the KB
    # rule to it"). Such an artifact is marked ``in_snapshot`` and ``is_kb`` is
    # False, so the whole frontmatter/structure contract is skipped here. A
    # companion / versioned KB document inside the same folder is ``is_kb=True``
    # and still validated; a programmatic ``Artifact(frontmatter=…)`` caller is
    # ``in_snapshot=False`` and unaffected.
    if getattr(a, "in_snapshot", False) and not a.is_kb:
        return False

    violations: list[_kb_validator.KbViolation] = []
    fm: Mapping[str, Any] | None

    if a.text is not None:
        # The real document: split off the frontmatter block and validate it,
        # then (for a KB document only) the body structure.
        block, body = _kb_validator.split_frontmatter(a.text)
        if block is None:
            # No frontmatter block at all: every required key is missing.
            violations.extend(
                _kb_validator.KbViolation("missing-key", key, f"required key {key!r} is absent")
                for key in REQUIRED_FRONTMATTER_KEYS
            )
        else:
            fm, load_violations = _kb_validator.load_frontmatter(block)
            if fm is None:
                violations.extend(load_violations)
            else:
                violations.extend(_kb_validator.validate_frontmatter(fm))
        if a.is_kb:
            violations.extend(_kb_validator.validate_structure(body))
    else:
        # Programmatic caller: validate the parsed frontmatter mapping. A
        # ``None`` mapping means the document had no (parseable) frontmatter, so
        # every required key is missing. No ``text`` means no structural checks.
        fm = a.frontmatter
        if fm is None:
            violations.extend(
                _kb_validator.KbViolation("missing-key", key, f"required key {key!r} is absent")
                for key in REQUIRED_FRONTMATTER_KEYS
            )
        else:
            violations.extend(_kb_validator.validate_frontmatter(fm))

    if not violations:
        return False
    return [_violation_hit(v) for v in violations]


# honest-gates 1.7.0 (task 10.4 / R4.5): the icon-reference kinds the linter
# resolves against the **committed manifests** via ``icon_refs.resolve``. An
# ``unresolved`` status among them is an ERROR naming the offending cell id — a
# guessed/typo id renders as an empty box:
#
#   * ``resIcon`` / ``grIcon`` — an ``mxgraph.aws4.<id>`` against ``aws4-icons.json``;
#   * ``azure2``               — an ``img/lib/azure2/…`` path against ``azure2-shapes.json``;
#   * ``oci-slug``             — an ``ociSlug=<slug>`` marker against ``oci-stencil-digests.json``.
#
# Deliberately excluded here (design §6, R4.5):
#   * ``image`` (file-path) refs — the on-disk asset may be absent at lint time,
#     so path→asset verification is the Icon_Verifier's business, not the
#     linter's; the linter never blocks on a well-formed asset path.
#   * ``oci-glyph`` — the page-level glyph digest binds to a **slug** only when
#     both are present, a page-level pairing the standalone linter cannot do
#     (``icon_refs._glyph_sibling_slug`` returns ``None`` on the linter path).
#     A committed OCI golden example carries the embedded glyph but no
#     ``ociSlug=`` marker yet (task 5.2 emits the marker from the builder), so
#     the glyph→slug binding is the Icon_Verifier's job (R4.1), which walks the
#     whole page. The linter would otherwise reverse-look-up a page-wide digest
#     against per-slug digests and never match — a false ERROR on every OCI node.
#   * ``generic-shape`` — a base draw.io shape, resolved against
#     ``generic-icons.yaml`` by the verifier, not a manifest id.
_MANIFEST_REF_KINDS = frozenset({"resIcon", "grIcon", "azure2", "oci-slug"})


def _workspace_root_for(path: str | None):
    """Best-effort workspace root for an artifact path.

    Walk up from the artifact's directory to the nearest ancestor that contains
    a ``mappings/`` directory (the committed manifests live there). When none is
    found — a programmatic artifact, or a file outside a workspace — return
    ``None`` so ``icon_refs.load_sources`` falls back to the manifests bundled
    with the package (design §6 — "committed manifests only", never the fetched
    packs).
    """
    from pathlib import Path as _Path

    if not path:
        return None
    try:
        here = _Path(path).resolve().parent
    except OSError:
        return None
    for candidate in (here, *here.parents):
        if (candidate / "mappings").is_dir():
            return candidate
    return None


# ``icon_refs.load_sources`` reads several JSON/YAML manifests off disk; cache
# the loaded :class:`IconSources` per workspace root so linting a whole tree does
# not re-read the manifests for every page. Keyed by the resolved root (or
# ``None`` for the bundled fallback).
# Linter-side, not planner state (1.15.0 audit): it caches files of a workspace
# root, never a layout input, and is read-only after load; it is registered in
# ``tests/test_plan_context.py`` as an intentionally process-wide cache.
_ICON_SOURCES_CACHE: dict[Any, Any] = {}


def _icon_sources_for(path: str | None):
    """Return the cached :class:`icon_refs.IconSources` for ``path``'s workspace."""
    from pathlib import Path as _Path

    from rule_engine import icon_refs as _icon_refs

    root = _workspace_root_for(path)
    key = str(root) if root is not None else None
    if key not in _ICON_SOURCES_CACHE:
        _ICON_SOURCES_CACHE[key] = _icon_refs.load_sources(root if root is not None else _Path("."))
    return _ICON_SOURCES_CACHE[key]


def _check_icon_resolved(a: Artifact):
    """icon-resolved: an unresolved placeholder OR an unknown manifest id (ERROR).

    honest-gates 1.7.0 (task 10.4 / R4.5) keeps the pre-1.7 **placeholder**
    behaviour — an empty style, ``shape=none``, or a ``data:image/svg`` URI is an
    unresolved icon — *and* additionally resolves the parsed
    ``resIcon`` / ``grIcon`` / ``azure2`` / ``oci-*`` references against the
    **committed manifests** (``aws4-icons.json``, ``azure2-shapes.json``,
    ``oci-stencil-digests.json``) via :func:`icon_refs.resolve`. An
    ``unresolved`` status among those kinds — a guessed or mistyped stencil id
    that would render as an empty box — is an ERROR whose offender is the
    **cell id** carrying it.

    Since 1.10.2, an ``image=data:image/svg...`` inline glyph is a **resolved**
    icon when it carries an ``iconRef=<assets/vendor/...>`` companion token
    (``diagram_layout.image_icon`` emits that pair so the glyph renders in the
    draw.io editor while the asset path stays reverse-identifiable): the
    placeholder check exempts it (see ``cli._icon_descriptor_for_style``), and
    the manifest-backed check takes the ``image`` ref's identity from ``iconRef``
    (see ``icon_refs.extract_refs``). A **bare** ``image=data:...`` with no
    companion path is still an unresolved placeholder.

    File-path (``image``) refs are **not** resolved here: they are the
    Icon_Verifier's business because the referenced asset may be absent at lint
    time (design §6). A ``skipped`` status (a manifest not committed) never
    blocks — fail-honest — and a ``resolved`` id passes silently.
    """
    if not _is_diagram(a):
        return False
    # 1.11.0 WS4: C4 boxes carry no provider icon — nothing to resolve.
    if _is_c4_diagram(a):
        return False

    hits: list[RuleHit] = []

    # (1) Placeholder markers — unchanged pre-1.7 behaviour.
    if any(_icon_is_unresolved(icon) for icon in a.icons):
        hits.append(RuleHit(reason="unresolved-placeholder"))

    # (2) Manifest-backed resolution of the parsed references (committed
    # manifests only). Import lazily so a programmatic artifact with no
    # ``icon_refs`` never pays the manifest-load cost.
    refs = list(getattr(a, "icon_refs", ()) or ())
    manifest_refs = [r for r in refs if getattr(r, "kind", None) in _MANIFEST_REF_KINDS]
    if manifest_refs:
        from rule_engine import icon_refs as _icon_refs

        sources = _icon_sources_for(a.path)
        for ref in manifest_refs:
            status, detail = _icon_refs.resolve(ref, sources)
            if status == _icon_refs.UNRESOLVED:
                hits.append(
                    RuleHit(
                        offenders=(ref.cell_id,) if ref.cell_id else (),
                        reason=detail or f"unresolved-{ref.kind}",
                    )
                )

    return hits if hits else False


def _secret_applies(a: Artifact) -> bool:
    """True when ``secret-safety`` applies to this artifact.

    It applies to any snapshot file, and — per R3.5 — to *any* artifact inside
    an ``inventory-*`` folder regardless of kind (a KB ``.md`` companion in a
    snapshot folder is scanned for secrets as well as validated as a document).
    """
    return _is_snapshot(a) or bool(getattr(a, "in_snapshot", False))


def _secret_hits(a: Artifact) -> list[RuleHit]:
    """Return the ``secret-safety`` hits for one artifact (offenders locate only).

    honest-gates 1.7.0 (task 10.3 / R3): a ``.json`` snapshot is parsed and walked
    with :func:`secret_safety.find_secrets` (RFC 6901 pointers); any other text —
    ``.md`` / ``.yaml`` / ``.txt`` / ``.csv``, or a ``.json`` that does not parse —
    goes through :func:`secret_safety.scan_text` (``line:<n>`` locations). Every
    offender is a **JSON pointer or a line number**; a secret *value* is never
    placed in a finding (design §2 — "a finding never includes a secret value").
    An unparsable ``.json`` snapshot is scanned as text here *and* also carries a
    ``parse-error`` (set by ``cli._parse_snapshot``); the two coexist because a
    snapshot has no model to skip.
    """
    text = a.text if a.text is not None else a.content
    is_json = bool(a.path) and str(a.path).lower().endswith(".json")

    hits: list[_secret_safety.SecretHit] = []
    if text is not None:
        if is_json:
            try:
                parsed = json.loads(text)
            except (json.JSONDecodeError, ValueError):
                # An unparsable snapshot .json: fall back to a text scan so a
                # secret in a malformed file is still caught (the parse-error is
                # reported separately by the parse-error rule).
                hits = _secret_safety.scan_text(text)
            else:
                hits = _secret_safety.find_secrets(parsed)
        else:
            hits = _secret_safety.scan_text(text)

    rule_hits = [
        RuleHit(offenders=(hit.location,) if hit.location else (), reason=hit.kind) for hit in hits
    ]
    if a.contains_secret and not rule_hits:
        # A programmatic caller that asserts the file contains a secret without
        # supplying text: honour the flag with a value-free finding.
        rule_hits.append(RuleHit(reason="contains-secret"))
    return rule_hits


def _check_secret_safety(a: Artifact):
    """secret-safety: a snapshot file contains a secret/key/SecureString (CRITICAL).

    Delegates to :mod:`rule_engine.secret_safety`, the single shared vocabulary
    (design §5), so the Linter and the redactor cannot disagree about what a
    secret is. Applies to any snapshot file and any in-snapshot text (R3.5). Each
    finding's offender is a JSON pointer or a ``line:<n>`` location only — never
    the secret value.
    """
    if not _secret_applies(a):
        return False
    hits = _secret_hits(a)
    return hits if hits else False


def _check_title_versioned(a: Artifact) -> bool | RuleHit:
    """title-versioned: a diagram has no fully-formed versioned title (WARNING).

    Structural in 1.7.0 (R1.11): the CLI sets ``title_cell`` only when a text
    cell's label matches the *whole* title format
    (``<provider> <workload> — <boundary> / <region> | <date> | vN``) **and**
    ``date`` is a real calendar date. So a ``title_cell`` of ``None`` means no
    cell matched the full format — the rule fires. A stray ``vN`` token in an
    unrelated cell no longer satisfies it.

    For programmatic callers that still pass a plain title string, the legacy
    version+date substring check is kept as a fallback so a partial title
    (missing the version or the date) also fires.
    """
    if not _is_diagram(a):
        return False
    title = a.title_cell
    if title is None:
        # No cell matched the full versioned-title format. There is no cell to
        # name, so ``offenders`` is empty by construction; the reason says why.
        return RuleHit(
            offenders=(),
            reason="no-title-cell-matches-format: expected "
            "'<provider> <workload> — <boundary> / <region> | YYYY-MM-DD | vN' "
            "(single-word provider and region, em dash, real date); a design-time "
            "diagram (companion 'design_time: true') may omit the boundary / region",
        )
    missing = [
        name
        for name, found in (
            ("version", _VERSION_RE.search(title)),
            ("date", _ISO_DATE_RE.search(title)),
        )
        if not found
    ]
    if not missing:
        return False
    return RuleHit(offenders=(), reason="title-missing-" + "-and-".join(missing))


def _check_min_font_size(a: Artifact) -> bool:
    """min-font-size: a diagram carries text below MIN_FONT_SIZE px (WARNING).

    AWS diagram conventions require a >= 12px font floor for readability and
    accessibility (diagram-standards.md "Accessibility & Contrast"). The check
    inspects ``font_sizes`` harvested from the diagram's ``fontSize=<n>`` style
    tokens; an empty list means the sizes were not parsed and the rule is
    skipped (never a false positive on a programmatic Artifact).
    """
    if not _is_diagram(a):
        return False
    return any(int(fs) < MIN_FONT_SIZE for fs in a.font_sizes)


def _check_mermaid_type(a: Artifact) -> bool:
    """mermaid-type: Mermaid used for a non sequence/flow/state diagram (WARNING)."""
    if not _is_diagram(a):
        return False
    if (a.source_format or "").lower() != "mermaid":
        return False
    dtype = (a.diagram_type or "").lower()
    return dtype not in _MERMAID_ALLOWED_TYPES


# --- Geometry-aware rules (REVIEW.md D2/D3/D6) ---------------------------------
# These operate on the optional ``geometry`` attached by the CLI .drawio parser
# (rule_engine.geometry.DiagramGeometry). When no geometry is present (a
# programmatic artifact or a non-diagram), each predicate returns False, so the
# rule never fires spuriously.


def _geometry_of(a: Artifact):
    return getattr(a, "geometry", None) if _is_diagram(a) else None


def _offender_ids(findings) -> tuple[str, ...]:
    """Flatten a geometry check's return value into a tuple of offender ids.

    The geometry checks return either ``List[str]`` (node/edge ids),
    ``List[Tuple[str, str]]`` (an id pair, or an ``(id, reason)`` pair), or
    ``List[Tuple[str, str, float]]`` (id pair + gap). Every leading string in
    each tuple that is not the trailing reason is an offender id. To keep the
    behaviour simple and stable, we collect every ``str`` element of each entry
    that is not the last element when the last element is a reason string; for
    ``(id, reason)`` shapes this keeps the id, and for ``(idA, idB)`` /
    ``(idA, idB, gap)`` shapes it keeps both ids. Duplicates are removed while
    preserving order.
    """
    ids: list[str] = []

    def _add(value: str) -> None:
        if value and value not in ids:
            ids.append(value)

    for entry in findings:
        if isinstance(entry, str):
            _add(entry)
        elif isinstance(entry, (tuple, list)):
            for element in entry:
                if isinstance(element, str):
                    _add(element)
    return tuple(ids)


def _first_reason(findings) -> str:
    """Return the first reason string among the geometry findings, if any.

    Used to drive ``reason_escalations`` (e.g. ``edge-routing``'s
    ``*-through-*`` / ``pierces-target-*`` crossing escalation). For an
    ``(id, reason)`` tuple the reason is the last element; a bare-id shape has
    no reason.
    """
    reasons = []
    for entry in findings:
        if isinstance(entry, (tuple, list)) and len(entry) >= 2 and isinstance(entry[-1], str):
            reasons.append(entry[-1])
    # Prefer a reason that triggers an escalation so the strongest severity wins
    # even when it is not the first offender in document order.
    for reason in reasons:
        if ("through-" in reason) or ("pierces-" in reason):
            return reason
    return reasons[0] if reasons else ""


def _check_grid_alignment(a: Artifact):
    """grid-alignment: a node's absolute x/y is not a multiple of the grid (WARNING)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_grid_alignment(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="off-grid")


def _check_container_padding(a: Artifact):
    """container-padding: a node sits <1 grid step from / straddles a container.

    WARNING for ``flow``; the ``landscape`` escalation to ERROR now lives in the
    ``RuleSpec`` (task 10.1), so the predicate only reports the offenders.
    """
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    # 1.13.0 (review E5): a global/edge service or an external node is not a
    # spilled tier — it sits above/below the account by design.
    roles_by_cell = _node_roles_by_icon(a, _container_style_providers(a))
    node_styles = getattr(geo, "node_styles", {}) or {}

    def spill_exempt(nid: str) -> bool:
        from rule_engine.layout.base import role_scope

        st = node_styles.get(nid, "")
        if _geo._style_token(st, "external") == "1":
            return True
        tok = _geo._style_token(st, "scope")
        if tok is not None:
            return tok == "global"
        scopes = {role_scope(r) for r in roles_by_cell.get(nid, ())}
        return scopes == {"global"}

    findings = _geo.check_container_padding(geo, spill_exempt=spill_exempt)
    # 1.13.0: a member's caption printed across its container's left/right
    # border is a padding defect too (ERROR on landscape via the RuleSpec).
    outside = _geo.check_caption_outside_container(geo)
    hits: list[RuleHit] = []
    if findings:
        hits.append(RuleHit(offenders=_offender_ids(findings), reason="padding"))
    if outside:
        hits.append(
            RuleHit(
                offenders=tuple(dict.fromkeys(x for nid, cid, _o in outside for x in (nid, cid))),
                reason="caption-outside-container",
            )
        )
    # FB-HM-4: two names printed over each other. A distinct reason on the same
    # rule so the generic ``padding`` hit says what the reader sees. WARNING on
    # both classes (no escalation).
    over = _geo.check_node_caption_over_container_caption(geo)
    if over:
        hits.append(
            RuleHit(
                offenders=tuple(dict.fromkeys(x for nid, cid in over for x in (nid, cid))),
                reason="node-caption-over-container-caption",
                severity=Severity.WARNING,
            )
        )
    if not hits:
        return False
    return hits[0] if len(hits) == 1 else hits


def _check_container_dead_space(a: Artifact):
    """container-dead-space: a container is sized far larger than its children.

    The mirror of ``container-padding``: it flags a Boundary container whose area
    exceeds the summed footprint+padding demand of its direct children by more
    than the calibrated ratio (``geometry.DEAD_SPACE_RATIO`` = 5.0, set above the
    sparsest legitimate corpus tier so no shipped diagram false-positives).
    Advisory WARNING on both classes; a container with no direct children is
    skipped, never divided by zero (placement-and-gates Part C, R3.1/3.2/3.4).
    """
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_container_dead_space(geo)
    if not findings:
        return False
    # 1.10.7: an OUTER Boundary is judged at the tighter
    # ``geometry.OUTER_DEAD_SPACE_RATIO`` (2.5); name that in the reason.
    outer = any(_geo.is_outer_container(geo, cid) for cid, _ratio in findings)
    return RuleHit(
        offenders=_offender_ids(findings),
        reason="outer-dead-space" if outer else "dead-space",
    )


def _check_canvas_quality(a: Artifact):
    """canvas-quality: a lint-clean diagram that wastes the canvas or runs a wild
    aspect (Theme 25, advisory WARNING both classes).

    Separate from relationship lint — it asks "is the canvas used, is the aspect
    sane", the questions 09-crosscloud-landscape passed every relationship rule
    yet failed. Thresholds are calibrated against the shipped corpus so no golden
    false-positives (aspect > 2.6; 1.10.12 WS6: largest empty rectangle > 25% of
    the canvas, replacing the content-coverage test)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_canvas_quality(geo)
    if not findings:
        return False
    return [RuleHit(offenders=(subject,), reason=reason) for subject, reason in findings]


def _check_container_caption_overflow(a: Artifact):
    """container-caption-overflow: a container caption wider than its box (WS6).

    WARNING; a hit whose overflowing text prints over a node's icon or caption
    is reported separately as an ERROR on both classes (the SEP 09 VPC caption
    over "API Gateway (5 APIs)"). Reason ``caption-overflow:+<px>`` /
    ``caption-overprints-node:+<px>``; offenders = the container, then the
    overprinted nodes."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_container_caption_overflow(geo)
    if not findings:
        return False
    hits: list[RuleHit] = []
    for cid, over, nodes in findings:
        if nodes:
            hits.append(
                RuleHit(
                    offenders=(cid,) + tuple(nodes),
                    reason=f"caption-overprints-node:+{over}",
                    severity=Severity.ERROR,
                )
            )
        else:
            hits.append(RuleHit(offenders=(cid,), reason=f"caption-overflow:+{over}"))
    return hits


def _check_container_caption_empty(a: Artifact):
    """container-caption-empty: a Boundary container or group box has no caption
    text (WARNING, both classes). Reason ``caption-empty:<n>``; offenders = the
    unlabelled boxes."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    ids = _geo.check_container_caption_empty(geo)
    if not ids:
        return False
    return RuleHit(offenders=tuple(ids), reason=f"caption-empty:{len(ids)}")


def _check_container_caption_struck(a: Artifact):
    """container-caption-struck: a container or group border runs through another
    box's caption text (WARNING, both classes). Reason ``caption-struck:<n>``;
    offenders = the border owner, then the struck box, per pair."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    pairs = _geo.check_container_caption_struck(geo)
    if not pairs:
        return False
    return RuleHit(
        offenders=tuple(sorted({i for p in pairs for i in p})),
        reason=f"caption-struck:{len(pairs)}",
    )


def _check_sibling_size_uniformity(a: Artifact):
    """sibling-size-uniformity: aligned siblings with the same slot count differ
    in size (WS6, C8; WARNING, both classes)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_sibling_size_uniformity(geo)
    if not findings:
        return False
    return [RuleHit(offenders=ids, reason=reason) for ids, reason in findings]


def _container_style_providers(a: Artifact) -> list[str]:
    """The provider profile(s) a diagram's containers are judged against.

    The first whitespace token of the title cell names the provider
    (``aws Quick Partner Data — …``). A title naming none (``multicloud …``, or
    no title) is judged against the providers whose icons are drawn on the
    canvas (``_canvas_providers``); a canvas with no derivable provider is
    judged against none, so a neutral dashed box is never taken for, say,
    ``kubernetes.boundary``."""
    from rule_engine.constants import PROVIDERS

    token = ((a.title_cell or "").split() or [""])[0].lower()
    return [token] if token in PROVIDERS else _canvas_providers(a)


def _canvas_providers(a: Artifact) -> list[str]:
    """Providers (in ``PROVIDERS`` order) whose icon reverse index holds at least
    one icon drawn on the canvas. Empty when no drawn icon belongs to a provider."""
    from rule_engine import reconcile
    from rule_engine.constants import PROVIDERS

    signatures = {
        sig
        for sig in (reconcile._drawn_signature(r) for r in getattr(a, "icon_refs", None) or [])
        if sig is not None
    }
    if not signatures:
        return []
    found: list[str] = []
    for provider in PROVIDERS:
        try:
            reverse = reconcile._reverse_role_index(provider)
        except Exception:
            continue
        if any(sig in reverse for sig in signatures):
            found.append(provider)
    return found


def _check_container_style(a: Artifact):
    """container-style: a container drawn off its provider's declared colour (ERROR).

    Each drawn Boundary container is recognised against the
    ``containers.*.style`` entries of ``mappings/<provider>-icons.yaml`` (by its
    AWS ``grIcon``, else its shape signature); a recognised container whose
    ``strokeColor`` / ``fontColor`` differ from the declared style is a finding.
    An unrecognised container is skipped (``geometry.check_container_style``).
    """
    # 1.11.0 WS4: a C4 container is a neutral box, not a provider boundary —
    # there is no declared provider colour to match it against.
    if _is_c4_diagram(a):
        return False
    geo = _geometry_of(a)
    if geo is None or not getattr(geo, "container_styles", None):
        return False
    from rule_engine import geometry as _geo
    from rule_engine import icon_resolver

    providers = _container_style_providers(a)
    mappings: dict[str, Mapping[str, Any]] = {}
    for provider in providers:
        try:
            mappings[provider] = icon_resolver.load_mapping(provider).get("containers") or {}
        except icon_resolver.IconResolverError:
            continue
    findings = _geo.check_container_style(geo, providers, mappings)
    if not findings:
        return False
    return RuleHit(
        offenders=tuple(cid for cid, _reason in findings),
        reason="; ".join(reason for _cid, reason in findings),
    )


def _check_edge_routing(a: Artifact):
    """edge-routing: a non-orthogonal edge, or an edge whose run crosses a node.

    v1.5.1: an edge whose polyline passes through an unrelated node icon
    (``*-through-*``) is a hard routing defect on ANY class — a line drawn over
    an icon it does not connect (the ALB→S3 corridor cutting the S3 glyph). That
    escalates to ERROR so it blocks publication, not merely warns. A
    non-orthogonal edge with no node crossing stays a WARNING (a style nit, not a
    correctness failure).

    v1.5.4: the ``*-through-*`` family now also covers a **waypointed** edge
    whose real *orthogonal knee* path (not the raw diagonal between points)
    slices an unrelated icon (``knee-through-<node>``) — the devoxx ``e8``
    horizontal stub cutting the RDS glyph. It matches the same ``through-``
    escalation below, so it blocks publication like any other icon crossing.

    The icon-crossing escalation now lives in the ``RuleSpec``'s
    ``reason_escalations`` (task 10.1); the predicate reports the offending edge
    ids and a reason, and the RuleSpec raises ``*-through-*`` /
    ``pierces-target-*`` to ERROR on either class."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_routing(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason=_first_reason(findings))


def _check_node_overlap(a: Artifact):
    """node-overlap: two node icon boxes overlap (WARNING)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_node_overlap(geo)
    # 1.13.0: two names printed over each other (or over a neighbour's icon)
    # at the real caption width, while the icon-width footprints clear.
    captions = _geo.check_caption_overlap(geo)
    hits: list[RuleHit] = []
    if findings:
        hits.append(RuleHit(offenders=_offender_ids(findings), reason="overlap"))
    if captions:
        hits.append(RuleHit(offenders=_offender_ids(captions), reason="caption-overlap"))
    if not hits:
        return False
    return hits[0] if len(hits) == 1 else hits


def _check_arrow_style(a: Artifact):
    """arrow-style: an edge uses a filled/heavy arrowhead or a sub-1pt stroke (WARNING)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_arrow_style(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason=_first_reason(findings))


def _check_edge_bidirectional(a: Artifact):
    """edge-bidirectional: a double-headed arrow (WARNING, both classes).

    A two-way relationship is drawn as two single-ended edges (preferred) or an
    edge annotated request/response — never a single double-headed arrow, which
    hides an ambiguous dependency (AWS ``diagram-as-code``). An edge trips this
    when it sets both a non-``none`` ``startArrow`` and a non-``none``
    ``endArrow``; a single-head edge (the common case) never does. Requirement
    1 (Part A)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_bidirectional(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason=_first_reason(findings))


def _check_node_label_length(a: Artifact):
    """node-label-length: a service-node label is too long (WARNING, both classes).

    Node labels stay short — the service name — and explanatory prose belongs in
    a callout (``overlay=callout``), not crammed into the icon label, so the
    diagram stays localizable and accessible (AWS ``diagram-as-code``: "do not
    embed explanatory text into images; use short labels; use callouts"). A
    label trips the rule when it exceeds the word cap (> 4 whitespace-delimited
    words) OR the character cap (> 40 characters).

    The rule reads ``a.node_names`` only, which the CLI populates from **service
    icon cells** — Legend, Flow, title, and callout text cells are structurally
    excluded from ``node_names`` (they are text cells / the title cell), so a
    long legend or callout is never flagged. Requirement 2 (Part B)."""
    if not _is_diagram(a):
        return False
    offenders: list[str] = []
    for name in a.node_names:
        if not name:
            continue
        # 1.13.0 phase 3 (item 7d): a bare punctuation token (``+``, ``&``,
        # ``/``, ``-``) is a connector, not a word — "Syndicate Server (EE +
        # Syndi)" reads as four words, not five. Count only tokens carrying at
        # least one alphanumeric character.
        words = [w for w in name.split() if any(ch.isalnum() for ch in w)]
        if len(words) > LABEL_WORD_CAP or len(name) > LABEL_CHAR_CAP:
            offenders.append(name)
    if not offenders:
        return False
    return RuleHit(offenders=tuple(offenders), reason="label-too-long")


def _is_documentation_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True when ``ip`` falls inside a reserved Documentation_Range.

    The documentation ranges are the IPv4 TEST-NET blocks (RFC5737) and the
    IPv6 documentation prefix (RFC3849) — the ranges an example diagram should
    use. Part C / R3.2."""
    return any(ip in net for net in DOCUMENTATION_RANGES)


def _is_private_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True when ``ip`` is private / non-routable and so not a public literal.

    Covers stdlib ``is_private`` (RFC1918 and friends, loopback, link-local,
    unspecified, reserved, multicast) plus the shared-address / benchmarking
    ranges RFC6598 and RFC6815 that older ``is_private`` implementations miss.
    Part C / R3.2."""
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast:
        return True
    if getattr(ip, "is_unspecified", False) or getattr(ip, "is_reserved", False):
        return True
    return any(ip in net for net in _EXTRA_NONPUBLIC_RANGES)


def _is_network_diagram(a: Artifact) -> bool:
    """True when ``a`` is a Network_Diagram for the purposes of ``ip-range``.

    A Network_Diagram is a diagram whose ``diagram_class`` is ``landscape`` OR
    whose companion ``diagram_type`` carries the ``network`` lint profile. The
    profile is resolved from ``mappings/diagram-types.yaml`` (1.11.0 WS6, Req 6):
    a type whose ``TypeProfile.lint_profile == "network"`` is a Network_Diagram
    without a code edit here, so the data file — not this list — is the source of
    truth. The legacy hardcoded types (network / infrastructure / deployment)
    remain a fallback for a workspace that ships no profiles file, keeping pre-WS6
    behaviour byte-inert. A flow/application diagram that incidentally mentions an
    address is not evaluated (R3.3).

    1.11.0 WS8: a ``dataflow`` diagram is ALSO evaluated for ``ip-range`` (Req 8
    AC2) — a data-flow audit must not leak a real public address either."""
    if not _is_diagram(a):
        return False
    if _dataflow_lint_profile(a) is not None:
        return True
    if (a.diagram_class or DIAGRAM_CLASS_FLOW).lower() == DIAGRAM_CLASS_LANDSCAPE:
        return True
    if _network_lint_profile(a):
        return True
    dtype = (a.diagram_type or "").strip().lower()
    return dtype in _NETWORK_DIAGRAM_TYPES


def _is_network_component_or_flow(a: Artifact) -> bool:
    """True when ``a`` is a network, component, OR flow diagram (ITEM C,
    audit E-08).

    The class predicate the marker-overprint rules escalate on: a marker smeared
    across an account / VPC frame or over a service name is a *correctness*
    failure on the diagram kinds a reviewer reads a numbered flow off — a network
    as-built, a C4 component view, or a flow — so ``marker-on-container-border``
    and ``marker-label-collision`` are ERROR there and WARNING on a landscape
    inventory / other classes.

    ``component`` is deliberately NOT in :data:`_C4_DIAGRAM_TYPES` (those are the
    neutral-box context/container views) nor in ``_is_network_diagram`` (R2
    Finding 7), so it is recognised here by its own ``diagram_type`` token. A
    ``flow`` is the default diagram class, so this reads the class directly.

    A ``landscape`` inventory view is explicitly the WARNING side even though
    ``_is_network_diagram`` counts a landscape as a network diagram (for the
    ``ip-range`` scope): ITEM C wants a numbered-flow overprint to BLOCK only on
    the diagrams a reviewer reads an ordered flow off — the ``flow`` class, a
    ``component`` view, or a ``diagram_type``-declared network view — not on a
    dense as-built where markers are optional. So the landscape class short-
    circuits to False before the network test.

    Attribute reads are defensive (``getattr``) so a minimal programmatic
    diagram stand-in — which may carry only ``kind`` / ``geometry`` — still
    resolves to the ``flow`` default rather than raising."""
    dtype = (getattr(a, "diagram_type", None) or "").strip().lower()
    dclass = (getattr(a, "diagram_class", None) or DIAGRAM_CLASS_FLOW).strip().lower()
    if dclass == DIAGRAM_CLASS_LANDSCAPE:
        return False
    if dtype == "component" or dclass == DIAGRAM_CLASS_FLOW:
        return True
    return _is_network_diagram(a)


def _network_lint_profile(a: Artifact) -> bool:
    """True when ``a``'s ``diagram_type`` resolves to a profile scoped on the
    ``network`` lint profile (1.11.0 WS6, Requirement 6 AC1).

    The profile registry (``mappings/diagram-types.yaml``) is the data-defined
    source of truth: the ``network`` type declares ``lint_profile: network``, and
    any future type aliased to it is recognized here with no code change. A
    workspace with no profiles file resolves to ``None`` and this is a byte-inert
    no-op (the legacy ``_NETWORK_DIAGRAM_TYPES`` fallback then decides). Reading a
    profile is side-effect-free and cached; the import is lazy so linter module
    load stays cheap and import order is irrelevant."""
    dtype = (a.diagram_type or "").strip()
    if not dtype:
        return False
    from rule_engine.diagram_profiles import load_type_profile

    profile = load_type_profile(dtype)
    return profile is not None and (profile.lint_profile or "").lower() == "network"


def _access_lint_profile(a: Artifact):
    """The access :class:`TypeProfile` for ``a``, or ``None``.

    Mirrors :func:`_network_lint_profile` but for the ``access`` lint profile
    (1.11.0 WS7, Requirement 7). Returns the resolved profile (so the caller can
    read its ``node_cap``) when ``a``'s ``diagram_type`` resolves to a profile
    scoped on ``lint_profile: access``, else ``None``. Data-defined: a future
    type aliased to the access profile is recognized with no code edit, and a
    workspace with no profiles file resolves to ``None`` (byte-inert no-op). The
    import is lazy so linter module load stays cheap."""
    dtype = (a.diagram_type or "").strip()
    if not dtype:
        return None
    from rule_engine.diagram_profiles import load_type_profile

    profile = load_type_profile(dtype)
    if profile is not None and (profile.lint_profile or "").lower() == "access":
        return profile
    return None


def _dataflow_lint_profile(a: Artifact):
    """The dataflow :class:`TypeProfile` for ``a``, or ``None`` (1.11.0 WS8).

    Mirrors :func:`_network_lint_profile` / :func:`_access_lint_profile`: returns
    the resolved profile when ``a``'s ``diagram_type`` resolves to a profile
    scoped on ``lint_profile: dataflow``, else ``None``. Data-defined and
    byte-inert when no profiles file is present (Req 8 AC1/AC4). Lazy import so
    linter module load stays cheap."""
    dtype = (a.diagram_type or "").strip()
    if not dtype:
        return None
    from rule_engine.diagram_profiles import load_type_profile

    profile = load_type_profile(dtype)
    if profile is not None and (profile.lint_profile or "").lower() == "dataflow":
        return profile
    return None


#: PII / sensitive-data markers an auditor expects on a data store in a dataflow
#: diagram (Req 8 AC3). A node-label token matching one of these flags the node
#: as carrying regulated data.
_PII_MARKERS = (
    "pii",
    "personal",
    "gdpr",
    "pci",
    "phi",
    "sensitive",
    "ccpa",
)
#: Classification markers that SATISFY the rule — a data store whose label (or an
#: adjacent overlay) carries one of these is explicitly classified, so it is not
#: flagged. ``encrypted`` counts: an encrypted store declares its data posture.
_CLASSIFICATION_MARKERS = (
    "classified",
    "encrypted",
    "confidential",
    "restricted",
    "public-data",
    "tokenized",
    "anonymized",
    "redacted",
)


def _check_data_classification(a: Artifact):
    """data-classification: a PII data store in a dataflow diagram carries no
    classification marker (WARNING flow / ERROR landscape, Req 8 AC3).

    A data-flow audit must say, for every store of regulated data, HOW it is
    classified. The rule fires WHEN a dataflow diagram's on-diagram text names a
    node whose label flags PII (``pii`` / ``personal`` / ``gdpr`` / …) but does
    NOT also carry a classification marker (``encrypted`` / ``classified`` / …).
    Scope: only a dataflow diagram (``TypeProfile.lint_profile == dataflow``) is
    evaluated — every other diagram, and a workspace with no profiles file, is
    byte-inert. Offenders are the unclassified PII node labels."""
    if not _is_diagram(a):
        return False
    if _dataflow_lint_profile(a) is None:
        return False
    offenders: list[str] = []
    for name in a.node_names or ():
        low = name.lower()
        if any(m in low for m in _PII_MARKERS) and not any(
            c in low for c in _CLASSIFICATION_MARKERS
        ):
            offenders.append(name)
    if not offenders:
        return False
    return RuleHit(offenders=tuple(offenders), reason="unclassified-pii-store")


def _check_access_aggregation(a: Artifact):
    """access-aggregation: an access diagram that was not aggregated down to its
    node cap (WARNING flow / ERROR landscape, Req 7 AC3).

    An access diagram's job is to collapse a large account into a small
    ``principal → policy → resource`` graph. WHEN the drawn node count exceeds
    the access profile's ``node_cap`` (default 12), the diagram is an exploded
    mesh rather than an aggregated view, and the rule fires. Scope: only an
    access diagram (``TypeProfile.lint_profile == "access"``) is evaluated —
    every other diagram, and a workspace with no profiles file, is skipped
    entirely (byte-inert). The offender is the diagram's node count vs the cap."""
    if not _is_diagram(a):
        return False
    profile = _access_lint_profile(a)
    if profile is None:
        return False
    cap = profile.node_cap
    if not isinstance(cap, int) or cap <= 0:
        return False
    count = len(a.node_names or ())
    if count <= cap:
        return False
    return RuleHit(
        offenders=(f"{count} nodes",),
        reason=f"un-aggregated-access-over-cap-{cap}",
    )


def _on_diagram_text(a: Artifact) -> list[str]:
    """Collect the artifact's on-diagram text: node labels, edge labels, the
    Legend, and the Flow list (which carries callout-style prose lines).

    These are the text surfaces ``ip-range`` scans for an address literal
    (design C3). Each source is optional; a programmatic Artifact that sets only
    some of them contributes just those."""
    texts: list[str] = []
    for name in a.node_names:
        if name:
            texts.append(str(name))
    for edge in a.edges:
        label = getattr(edge, "label", None) if not isinstance(edge, Mapping) else edge.get("label")
        if label:
            texts.append(str(label))
    for lines in (a.legend_lines, a.flow_legend_lines):
        if lines:
            texts.extend(str(line) for line in lines if line)
    if a.title_cell:
        texts.append(str(a.title_cell))
    return texts


def _check_ip_range(a: Artifact):
    """ip-range: a Network_Diagram's on-diagram text carries a public IP (WARNING).

    Examples should use the reserved Documentation_Ranges (RFC5737 / RFC3849) or
    a private range, never a routable public address that could leak or clash
    with a real network (AWS Networking convention). The rule fires WHEN a
    Public_IP_Literal — a parseable global IP that is neither a
    Documentation_Range nor private — appears in the on-diagram text of a
    Network_Diagram.

    Scope (R3.3): only a Network_Diagram is evaluated — ``diagram_class ==
    landscape`` OR companion ``diagram_type`` in {network, infrastructure,
    deployment}. A flow/application diagram is skipped entirely.

    A token that looks address-like but does not parse under ``ipaddress`` is
    ignored (never a finding), so prose is not mis-flagged. Part C /
    Requirement 3."""
    if not _is_network_diagram(a):
        return False
    offenders: list[str] = []
    for text in _on_diagram_text(a):
        for match in _IP_CANDIDATE_RE.findall(text):
            try:
                ip = ipaddress.ip_address(match)
            except ValueError:
                continue  # address-like but not a real address — ignore.
            if _is_documentation_ip(ip) or _is_private_ip(ip):
                continue
            if not ip.is_global:
                continue
            offenders.append(match)
    if not offenders:
        return False
    return RuleHit(offenders=tuple(offenders), reason="public-ip-literal")


def _check_container_overlap(a: Artifact):
    """container-overlap: two sibling boundary containers overlap.

    A proper nesting (Account ⊃ Region ⊃ AZ) is fine; two peer boundaries that
    partially overlap put shared canvas area under two labelled groups at once,
    so a node there is ambiguous about which boundary owns it. WARNING for
    ``flow``; raised to ERROR for ``landscape``, where the nested boundary
    hierarchy is the primary device keeping a big as-built legible (v1.3.x). The
    ``landscape`` escalation to ERROR now lives in the ``RuleSpec`` (task
    10.1)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_container_overlap(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="sibling-overlap")


def _check_edge_direction(a: Artifact):
    """edge-direction: an edge breaks the exit-right/bottom, enter-left/top contract.

    Every edge with explicit contact points must exit its source on the right or
    bottom half and enter its target on the left or top half — the single
    directional rule that removes most crossings on a dense diagram. WARNING for
    ``flow``; the ``landscape`` escalation to ERROR now lives in the ``RuleSpec``
    (task 10.1)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_direction(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason=_first_reason(findings))


def _check_text_padding(a: Artifact) -> bool | RuleHit:
    """text-padding: a text/legend/note box lacks uniform inner padding (WARNING).

    Every ``text;`` cell must set all four spacing* tokens so no line abuts the
    border (borderless title cells are exempt). ``text_padding_offenders`` is the
    list of offending styles harvested by the CLI parser; None means not parsed
    (rule skipped)."""
    if not _is_diagram(a):
        return False
    offenders = a.text_padding_offenders
    if offenders is None:
        return False
    if not offenders:
        return False
    return RuleHit(offenders=tuple(str(o) for o in offenders), reason="no-inner-padding")


def _check_corridor_sharing(a: Artifact):
    """corridor-sharing: two long edges share one straight corridor (WARNING)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_corridor_sharing(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="shared-corridor")


def _thirds_hits(findings, identical_marker: str):
    """Split exit/entry-thirds findings into an identical-contact hit (reported
    first; its reason carries ``exits-identical`` / ``entries-identical``, which
    the RuleSpec escalates to ERROR, 1.13.0) and a hit for the rest."""
    if not findings:
        return False
    same = [f for f in findings if identical_marker in f[1]]
    rest = [f for f in findings if identical_marker not in f[1]]
    hits: list[RuleHit] = []
    if same:
        hits.append(RuleHit(offenders=_offender_ids(same), reason=same[0][1]))
    if rest:
        hits.append(RuleHit(offenders=_offender_ids(rest), reason=_first_reason(rest)))
    return hits[0] if len(hits) == 1 else hits


def _check_exit_thirds(a: Artifact):
    """exit-thirds: same-side fan-out is not centred / even-thirds, or >3 exits (WARNING)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    return _thirds_hits(_geo.check_exit_thirds(geo), "-exits-identical")


def _check_edge_crosses_label(a: Artifact):
    """edge-crosses-label: a routed edge polyline crosses another node's label band (WARNING)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    # 1.10.7: the linter measures each caption at its real text width (the
    # engine's scored objective keeps the icon-width band, so goldens hold).
    pins = {e.id for e in geo.edges if e.pinned}
    findings = [
        f for f in _geo.check_edge_crosses_label(geo, caption_width=True) if f[0] not in pins
    ]
    # 1.10.12 WS2: an edge striking its OWN source/target caption (the bottom
    # drop through the name under its icon) is reported too, under its own
    # reason, instead of being exempt.
    own = [f for f in _geo.check_edge_crosses_own_label(geo) if f[0] not in pins]
    pinned_cuts = _geo.check_pin_crosses_caption(geo)
    hits = []
    if findings:
        hits.append(RuleHit(offenders=_offender_ids(findings), reason="crosses-label-band"))
    if own:
        hits.append(RuleHit(offenders=_offender_ids(own), reason="edge-crosses-own-label"))
    if pinned_cuts:
        hits.append(RuleHit(offenders=_offender_ids(pinned_cuts), reason="pin-crosses-caption"))
    return hits or False


def _check_edge_crosses_container_label(a: Artifact):
    """edge-crosses-container-label: a routed edge crosses a container's top caption (WARNING)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_crosses_container_label(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="crosses-container-caption")


def _check_edge_crosses_container(a: Artifact):
    """edge-crosses-container: a routed edge cuts through a Boundary container
    that neither endpoint belongs to (WARNING). A stronger companion to
    ``edge-crosses-container-label`` — that one guards only the top caption
    strip, this the whole interior."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_crosses_container(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="crosses-container-interior")


def _check_edge_on_container_border(a: Artifact):
    """edge-on-container-border: a long axis-aligned edge leg coincides with a
    Boundary container border it does not belong to (WARNING). A grid-aligned
    corridor allocated beside a non-grid-aligned container edge lands ~2px off
    it and reads as riding the border (diagram-standards: *a long vertical never
    coincides with a container border*)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_on_container_border(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="rides-container-border")


def _check_geometric_containment(a: Artifact):
    """geometric-containment: a node drawn INSIDE a Boundary it is not a
    structural member of (Theme 27). The "lint-clean but structurally wrong"
    class — an external peer node visually inside the account box. WARNING by
    default; ERROR on landscape (via RuleSpec) and on a network diagram
    (escalated here)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_geometric_containment(geo)
    if not findings:
        return False
    offenders = _offender_ids(findings)
    if _is_network_diagram(a):
        return RuleHit(
            offenders=offenders, reason="node-inside-nonmember-boundary", severity=Severity.ERROR
        )
    return RuleHit(offenders=offenders, reason="node-inside-nonmember-boundary")


def _node_roles_by_icon(a: Artifact, providers: Sequence[str]) -> dict[str, frozenset[str]]:
    """Map each service vertex's cell id to the set of diagram roles its icon can
    stand for, reverse-mapped through the committed ``icon-index.json`` (1.11.0
    ITEM A).

    Reuses the exact reverse-map ``reconcile.drawn_roles`` uses — an icon can be
    shared by several roles (a GCP CDN and load-balancer both use the Networking
    category icon), so a node contributes the *set* of roles its icon can stand
    for. The icon references are the ones the CLI already extracted onto the
    Artifact (``a.icon_refs``), keyed by ``IconRef.cell_id``; providers are the
    diagram's title provider(s). Pure and offline (no page re-parse)."""
    from rule_engine import reconcile

    refs_by_cell: dict[str, list[Any]] = {}
    for ref in getattr(a, "icon_refs", None) or []:
        refs_by_cell.setdefault(getattr(ref, "cell_id", ""), []).append(ref)

    reverse_by_provider = {}
    for provider in providers:
        try:
            reverse_by_provider[provider] = reconcile._reverse_role_index(provider)
        except Exception:
            continue

    out: dict[str, frozenset[str]] = {}
    for cid, refs in refs_by_cell.items():
        roles: set = set()
        for ref in refs:
            signature = reconcile._drawn_signature(ref)
            if signature is None:
                continue
            for reverse in reverse_by_provider.values():
                roles |= reverse.get(signature, frozenset())
        if roles:
            out[cid] = frozenset(roles)
    return out


def _check_scope_placement(a: Artifact):
    """scope-placement: a node drawn geometrically inside a boundary STRICTER
    than its EFFECTIVE role scope allows, independent of the declared container
    (1.11.0 ITEM A).

    The geometry companion to the ``layout()`` ``SpecError`` (which catches only
    the DECLARED-container case): a global/edge service inside a region/VPC
    (``global-in-region``), a regional service inside a VPC/network boundary
    (``regional-in-vpc``), a VPC-scoped service outside every VPC
    (``vpc-scoped-outside-vpc``), or an external actor/system inside the account
    (``external-in-account``). A node's effective scope is its ``scope=`` style
    token (``effective_scope``'s override, round-tripped by the builder) else its
    role → ``ROLE_SCOPE`` (role recovered from the node's icon reference via the
    committed ``icon-index.json`` reverse map); an unresolvable scope is NOT
    judged, so the rule never invents a scope and is default-inert on the clean
    corpus. ERROR on a network diagram; WARNING otherwise. Lint-only (NOT in the
    solver oracle)."""
    # A C4 container is a neutral box, not a provider boundary — there is no
    # declared container style to classify, so there is nothing to judge.
    if _is_c4_diagram(a):
        return False
    geo = _geometry_of(a)
    if geo is None or not getattr(geo, "nodes", None):
        return False
    from rule_engine import geometry as _geo
    from rule_engine import icon_resolver
    from rule_engine.layout.base import is_vpc_edge as _is_vpc_edge_role
    from rule_engine.layout.base import role_scope

    providers = _container_style_providers(a)
    mappings: dict[str, Mapping[str, Any]] = {}
    for provider in providers:
        try:
            mappings[provider] = icon_resolver.load_mapping(provider).get("containers") or {}
        except icon_resolver.IconResolverError:
            continue

    node_styles = getattr(geo, "node_styles", {}) or {}
    roles_by_cell = _node_roles_by_icon(a, providers)

    def _style_token(nid: str, name: str) -> str | None:
        return _geo._style_token(node_styles.get(nid, ""), name)

    def _explicit_scope(nid: str) -> str | None:
        tok = _style_token(nid, "scope")
        return tok if tok in ("network", "regional", "global") else None

    def scope_of(nid: str) -> str | None:
        # 1. explicit scope= override, faithfully round-tripped from NodeSpec.scope.
        tok = _explicit_scope(nid)
        if tok is not None:
            return tok
        # 2. role -> ROLE_SCOPE. The role is recovered from the icon reference;
        #    an icon shared by roles that DISAGREE on scope (including a role with
        #    no ROLE_SCOPE entry, e.g. the Azure Application Gateway icon that
        #    reverse-maps to both app_gateway and waf) is ambiguous -> NOT judged,
        #    so the rule never invents a scope.
        roles = roles_by_cell.get(nid)
        if roles:
            scopes = {role_scope(r) for r in roles}
            if len(scopes) == 1:
                only = next(iter(scopes))
                if only is not None:
                    return only
        # 3. unclassified -> not judged.
        return None

    def scope_is_explicit(nid: str) -> bool:
        # The provider-DEPENDENT cases (regional-in-vpc, vpc-scoped-outside-vpc)
        # fire ONLY when the node carries an explicit scope= override, because
        # the provider-agnostic ROLE_SCOPE fallback cannot express per-provider
        # nuance (Azure SQL regional; EFS correctly outside the VPC). The
        # provider-INDEPENDENT cases (global-in-region, external-in-account) fire
        # from the role fallback too — the owner's precision-over-noise rule.
        return _explicit_scope(nid) is not None

    def is_external(nid: str) -> bool:
        return _style_token(nid, "external") == "1"

    def is_vpc_edge(nid: str) -> bool:
        # E-EDGE: a node is a VPC-edge device when ANY role its icon
        # reverse-maps to is one (IGW / NAT / VPN / Transit gw / egress-only
        # IGW). A cell with no resolvable role is not an edge device (not
        # judged), so the new ``edge-service-in-subnet`` case is default-inert.
        roles: AbstractSet[str] = roles_by_cell.get(nid) or set()
        return any(_is_vpc_edge_role(r) for r in roles)

    # 1.13.0: provider-aware role scope (profiles/service-scope.yaml). Only a
    # diagram whose title names exactly ONE provider is judged by role; a
    # multi-cloud / unknown title has no single Service Scope table to apply.
    provider_scope = None
    title_token = ((a.title_cell or "").split() or [""])[0].lower()
    if title_token in providers and len(providers) == 1:
        from rule_engine.layout.base import provider_role_scope

        def provider_scope(nid: str) -> str | None:
            # An icon can stand for several roles (the RDS icon is managed_sql
            # and managed_mysql; GCP's Security category icon is secrets_store
            # AND network_firewall). At least one role must be LISTED in the
            # provider table and every listed role must agree; an unlisted
            # role whose generic ROLE_SCOPE contradicts it makes the icon
            # ambiguous -> not judged. An icon with no listed role (e.g. AWS
            # Lambda) is never judged by role.
            roles = roles_by_cell.get(nid)
            if not roles:
                return None
            listed = {s for r in roles if (s := provider_role_scope(r, title_token))}
            if len(listed) != 1:
                return None
            only = next(iter(listed))
            for r in roles:
                if provider_role_scope(r, title_token) is not None:
                    continue
                generic = role_scope(r)
                if generic is None:
                    continue
                if ("network" if generic == "network" else "outside_vpc") != only:
                    return None
            return only

    findings = _geo.check_scope_placement(
        geo,
        scope_of,
        is_external,
        providers,
        mappings,
        scope_is_explicit=scope_is_explicit,
        is_vpc_edge=is_vpc_edge,
        provider_scope=provider_scope,
    )
    if not findings:
        return False
    offenders = _offender_ids(findings)
    reason = "; ".join(r for _nid, r in findings)
    if _is_network_diagram(a):
        return RuleHit(offenders=offenders, reason=reason, severity=Severity.ERROR)
    return RuleHit(offenders=offenders, reason=reason)


def _check_edge_crosses_title(a: Artifact):
    """edge-crosses-title: a route runs through the reserved title band (Theme 26,
    WARNING). The title cell sits in a band at the top of the canvas; an edge
    routed up above the top node row runs straight through it and overdraws the
    title (the 09 defect)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_crosses_title(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="crosses-title-band")


def _check_edge_escapes_container(a: Artifact):
    """edge-escapes-container: a route between two nodes of ONE container leaves
    that container's interior (1.10.6, WARNING). An edge whose endpoints share a
    Boundary box is drawn inside that box; a run that steps out of it — into the
    strip between a region and its account, or out of the account into the right
    margin — reads as a relationship with something outside the box and crosses
    its border twice for nothing."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_escapes_container(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="leaves-common-container")


def _check_edge_crosses_legend(a: Artifact):
    """edge-crosses-legend: a route runs through, or along within one grid step
    of, a Flow / Legend box (1.10.6, WARNING). ``edge-routing`` always described
    keeping edges clear of the right-side furniture but never read the text
    boxes, so a run riding the Flow box's left border linted clean."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_crosses_legend(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="crosses-flow-legend-box")


def _check_edge_jog(a: Artifact):
    """edge-jog: an edge between two DIRECTLY FACING nodes (the next node on the
    same row, or directly below in the same column, nothing between) is drawn
    with a jog instead of one straight segment (1.10.6, WARNING). A straight line
    is the most readable route there is, so a directly-opposite target keeps it
    and the siblings spread around it (diagram-standards → *straight line keeps
    the centre*)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_jog(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason=findings[0][1])


def _check_entry_thirds(a: Artifact):
    """entry-thirds: several edges arrive on one target face at merged/duplicate points.

    The entry-side mirror of ``exit-thirds`` (v1.5.1). Two edges landing on one
    target face at the same contact point read as a single doubled line at the
    glyph (the buggy example's two ``EC2 → RDS`` edges both at ``entryX=0,
    entryY=0.5``). WARNING for ``flow``; raised to ERROR for ``landscape``, where
    a dense as-built must keep every arrival distinct — matching how the other
    routing-family rules (``edge-direction``/``edge-float``) escalate. The
    ``landscape`` escalation to ERROR now lives in the ``RuleSpec`` (task
    10.1)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    return _thirds_hits(_geo.check_entry_thirds(geo), "-entries-identical")


def _check_edge_float(a: Artifact):
    """edge-float: an edge declares no explicit exit/entry contact point.

    WARNING for ``flow``; the ``landscape`` escalation to ERROR now lives in the
    ``RuleSpec`` (task 10.1), where every edge must fix its contact points so the
    directional contract is enforceable and the perimeter router cannot drift a
    side."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_float(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="no-contact-points")


# A numeric flow marker used as an on-edge label: "1", "2", … (see
# diagram-standards → Mandatory Edge Labels / Numbered Flow Legend).
_NUMERIC_MARKER_RE = re.compile(r"^\s*(\d+)\s*$")


def _numeric_flow_markers(a: Artifact) -> list[int]:
    """Return the numeric flow markers used as edge labels, ascending."""
    markers = []
    for e in a.edges:
        label = getattr(e, "label", None)
        if label is None:
            continue
        m = _NUMERIC_MARKER_RE.match(str(label))
        if m:
            markers.append(int(m.group(1)))
    return sorted(set(markers))


def _check_flow_legend(a: Artifact):
    """flow-legend: numeric edge markers without a covering ``Flow`` legend (WARNING).

    diagram-standards (*Numbered Flow Legend*): when a diagram labels its edges
    with numeric markers, it must carry a ``Flow`` legend cell listing one
    ``N. <description>`` line per marker, in ascending order. Diagrams that use
    descriptive prose labels instead of numeric markers are unaffected.

    Documented in ``diagram-lint.md`` since the first ruleset but only implemented
    in v1.6.0: the generator emitted the Flow cell, so every generated diagram
    happened to comply and the missing check went unnoticed — a ruleset/code drift
    of the same kind 1.5.3 and 1.5.4 closed for other rules. A hand-authored
    diagram that numbered its edges and forgot the legend linted clean.
    """
    if not _is_diagram(a):
        return False
    markers = _numeric_flow_markers(a)
    if not markers:
        return False
    if a.flow_source == "missing":
        # 1.13.0: the steps are written nowhere — no on-canvas Flow cell and no
        # companion ``## Flow`` section. ERROR (reason_escalations).
        return RuleHit(offenders=tuple(f"marker-{n}" for n in markers), reason="flow-steps-missing")
    if a.flow_legend_lines is None:
        # Not parsed (programmatic artifact): skip rather than assume a failure.
        return False
    lines = [str(line).strip() for line in a.flow_legend_lines]
    if not lines:
        # Numeric markers used, but there is no Flow cell at all (1.13.0: every
        # marker is an offender).
        return RuleHit(offenders=tuple(f"marker-{n}" for n in markers), reason="no-flow-cell")
    # Line 1 is the heading ``Flow``; the rest must cover every marker.
    covered: set[int] = set()
    for line in lines[1:]:
        covered.update(flow_step_numbers(line))
    uncovered = sorted(set(markers) - covered)
    if not uncovered:
        return False
    return RuleHit(
        offenders=tuple(f"marker-{n}" for n in uncovered),
        reason="uncovered-markers:" + ",".join(str(n) for n in uncovered),
    )


def _check_text_contrast(a: Artifact):
    """text-contrast: a label below WCAG 4.5:1 (3:1 for large text) against its
    backdrop (WARNING, 1.15.0). See :mod:`rule_engine.contrast` for the backdrop
    model; an unresolvable colour is skipped."""
    if not _is_diagram(a) or not a.style_cells:
        return False
    found = _contrast.text_contrast_findings(a.style_cells)
    if not found:
        return False
    return RuleHit(
        offenders=tuple(cid for cid, _ in found),
        reason=found[0][1] if len(found) == 1 else f"{found[0][1]} (+{len(found) - 1} more)",
    )


def _check_line_contrast(a: Artifact):
    """line-contrast: an edge stroke below 3:1 against its backdrop (page background or filled parent)."""
    if not _is_diagram(a) or not a.style_cells:
        return False
    found = _contrast.line_contrast_findings(a.style_cells)
    if not found:
        return False
    return RuleHit(
        offenders=tuple(cid for cid, _ in found),
        reason=found[0][1] if len(found) == 1 else f"{found[0][1]} (+{len(found) - 1} more)",
    )


_NON_ALNUM_RE = re.compile(r"[\W_]+", re.UNICODE)


#: ``markers 1-9`` / ``steps 2–5``: a cited range of marker numbers.
_MARKER_RANGE_RE = re.compile(
    r"\b(?:markers?|steps?|flows?)\s+(\d+)\s*[\u2013\u2014-]\s*(\d+)", re.IGNORECASE
)


def _norm_text(text: str) -> str:
    """Casefold, every run of non-alphanumerics becomes one space, edges trimmed
    and padded with a space so a plain ``in`` test matches whole words only."""
    return " " + _NON_ALNUM_RE.sub(" ", text.casefold()).strip() + " "


def _label_in_companion(label: str, body: str) -> bool:
    """A label appears when its normalised text (or, for a multi-line label, the
    normalised text of any one line; or the label without a trailing
    ``-standby``) is a whole-word substring of the normalised companion."""
    candidates = [label, *label.splitlines()]
    if label.casefold().endswith("-standby"):
        candidates.append(label[: -len("-standby")])
    for cand in candidates:
        norm = _norm_text(cand)
        if norm.strip() and norm in body:
            return True
    return False


def _check_companion_elements(a: Artifact):
    """companion-elements: a node label, or a Flow step an edge marker refers to,
    that the companion document never mentions (WARNING, 1.15.0).

    Skipped when the companion is absent (``companion-doc`` owns that) or the
    artifact is not parsed. "Appears" is defined in ``diagram-lint.md``; offenders
    are node cell ids and ``step-<N>``."""
    if not _is_diagram(a) or a.companion_text is None or not a.node_cells:
        return False
    if (a.diagram_class or DIAGRAM_CLASS_FLOW).lower() == DIAGRAM_CLASS_LANDSCAPE:
        # shortcut: a landscape draws every enumerated resource (30-50 nodes);
        # its companion summarises, it does not enumerate. Revisit if landscape
        # companions start carrying a node table.
        return False
    body = _norm_text(a.companion_text)
    offenders: list[str] = []
    missing_labels = []
    for cid, label, _parent in a.node_cells:
        if label.strip() and _norm_text(label).strip() and not _label_in_companion(label, body):
            offenders.append(cid)
            missing_labels.append(label)
    missing_steps: list[int] = []
    listed = set(a.companion_cited_markers or ())
    for lo, hi in _MARKER_RANGE_RE.findall(a.companion_text):
        if 0 <= int(hi) - int(lo) <= 200:
            listed.update(range(int(lo), int(hi) + 1))
    # Steps are judged only when the companion cites markers at all (``marker 7``,
    # ``step 3``, ``(5)``); a companion that leaves the Flow to the canvas is not
    # held to repeating it. A bare numbered list is not a signal: unrelated
    # numbered lists (troubleshooting steps) made every other step look missing.
    if listed and a.flow_source != "companion" and a.flow_legend_lines:
        drawn = _drawn_markers(a)
        for line in a.flow_legend_lines[1:]:
            m = _FLOW_STEP_RE.match(str(line))
            if not m or int(m.group(1)) not in drawn:
                continue
            n = int(m.group(1))
            desc = _norm_text(re.sub(r"^\s*\d+\s*[.)]\s*", "", str(line)))
            if n not in listed and desc not in body:
                missing_steps.append(n)
    offenders.extend(f"step-{n}" for n in sorted(set(missing_steps)))
    if not offenders:
        return False
    parts = []
    if missing_labels:
        parts.append(f"labels-missing:{len(missing_labels)}")
    if missing_steps:
        parts.append("steps-missing:" + ",".join(str(n) for n in sorted(set(missing_steps))))
    return RuleHit(offenders=tuple(offenders), reason=";".join(parts))


def _check_node_naming(a: Artifact):
    """node-naming: duplicate node labels under one container, and mixed casing
    styles within one diagram (WARNING, 1.15.0). Definitions in
    :mod:`rule_engine.naming` and ``diagram-lint.md``."""
    if not _is_diagram(a) or not a.node_cells:
        return False
    hits: list[RuleHit] = []
    dups = _naming.duplicate_labels(a.node_cells)
    if dups:
        hits.append(
            RuleHit(
                offenders=tuple(cid for _k, ids in dups for cid in ids),
                reason="duplicate-labels:" + ",".join(k for k, _ in dups),
            )
        )
    mixed = _naming.mixed_casing(a.node_cells)
    if mixed:
        dominant, ids = mixed
        hits.append(RuleHit(offenders=tuple(ids), reason=f"mixed-casing:dominant={dominant}"))
    return hits or False


def _check_colour_blind(a: Artifact):
    """colour-blind: two semantic colours that merge under a simulated colour-vision
    deficiency and share every redundant channel (WARNING, 1.16.0). See
    :mod:`rule_engine.cvd`."""
    if not _is_diagram(a) or not a.cvd_cells:
        return False
    found = _cvd.colour_blind_findings(a.cvd_cells)
    if not found:
        return False
    return [RuleHit(offenders=tuple(ids), reason=reason) for ids, reason in found]


def _check_edge_protocol(a: Artifact):
    """edge-protocol: a boundary-crossing edge whose label and Flow step name no
    protocol (WARNING, 1.16.0); on a C4-like diagram (``c4-*``, ``context``,
    ``container``, ``component``) every node-to-node edge is judged. See :mod:`rule_engine.edge_metrics`."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    c4_like = (a.diagram_type or "").strip().lower() in _C4_LIKE_TYPES
    ids = _edge_metrics.missing_protocol(geo, a.flow_legend_lines, all_edges=c4_like)
    if not ids:
        return False
    return RuleHit(offenders=tuple(ids), reason=f"no-protocol:{len(ids)}")


def _check_edge_bends(a: Artifact):
    """edge-bends: an edge with more than ``MAX_BENDS`` direction changes (WARNING, 1.16.0)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    found = _edge_metrics.excessive_bends(geo)
    if not found:
        return False
    worst = max(n for _, n in found)
    return RuleHit(
        offenders=tuple(eid for eid, _ in found),
        reason=f"bends-over-{_edge_metrics.MAX_BENDS}:max={worst}",
    )


def _check_back_edges(a: Artifact):
    """back-edges: many edges run against the flow axis (WARNING, 1.16.0)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    found = _edge_metrics.excessive_back_edges(geo, a.diagram_type)
    if found is None:
        return False
    back, total = found
    return RuleHit(offenders=tuple(back), reason=f"back-edges:{len(back)}/{total}")


def _check_stale_diagram(a: Artifact):
    """stale-diagram: companion ``next_review_date`` is before the injected
    ``today`` (WARNING, 1.16.0). Never reads the clock."""
    if not _is_diagram(a) or not _edge_metrics.is_stale(a.review_date, a.today):
        return False
    return RuleHit(offenders=(), reason=f"next-review-date:{a.review_date}<{a.today}")


def _check_companion_marker_ref(a: Artifact):
    """companion-marker-ref: the companion prose cites a marker number that is
    neither a Flow step nor an edge label (WARNING, both classes; 1.13.0
    phase 3). Only judged when the diagram has numeric markers. Reason
    ``unknown-marker:<n,...>``; offenders ``marker-<n>``."""
    if not _is_diagram(a) or not a.companion_cited_markers:
        return False
    drawn = _drawn_markers(a)
    if not drawn:
        return False
    known = set(drawn)
    for line in list(a.flow_legend_lines or [])[1:]:
        known.update(flow_step_numbers(str(line)))
    unknown = sorted(set(a.companion_cited_markers) - known)
    if not unknown:
        return False
    return RuleHit(
        offenders=tuple(f"marker-{n}" for n in unknown),
        reason="unknown-marker:" + ",".join(str(n) for n in unknown),
    )


#: An edge label that is only marker numbers (``7``, ``7, 8``, ``7/8``).
_MARKER_LIST_RE = re.compile(r"^[\d\s,/&+-]+$")
#: The explicit opt-out a Flow line carries when its step is deliberately not
#: drawn as an edge (a step described for context only).
NOT_DRAWN_TOKEN = "(not drawn)"


def _edge_marker_numbers(a: Artifact) -> set[int]:
    """Every marker number an edge label carries (single or listed)."""
    out: set[int] = set()
    for e in a.edges:
        label = str(getattr(e, "label", None) or "").strip()
        if label and _MARKER_LIST_RE.match(label):
            out.update(int(n) for n in re.findall(r"\d+", label))
    return out


def _drawn_markers(a: Artifact) -> set[int]:
    """Every marker number an edge label or a node / container marker (1.22.0)
    carries."""
    return _edge_marker_numbers(a) | {
        int(t.strip()) for _c, t in a.node_markers or () if t.strip().isdigit()
    }


def _check_flow_step_undrawn(a: Artifact):
    """flow-step-undrawn: a numbered Flow step no edge draws (WARNING).

    1.10.12 WS5 (C2). ``flow-legend`` checks the other direction (every edge
    marker has a Flow line), so a step whose edge was folded into the legend
    linted clean while its node lost its only relationship (SEP 05 #7, 06
    #7/#10/#11 leaving Bedrock orphaned, 07 #8/#9, 09 #17). A step that is
    deliberately context-only says so: its line carries ``(not drawn)``.
    offenders = ``step-<N>``; reason ``undrawn-steps:<N,...>``."""
    if not _is_diagram(a) or not a.flow_legend_lines:
        return False
    drawn = _drawn_markers(a)
    missing: list[int] = []
    for line in list(a.flow_legend_lines)[1:]:
        text = str(line)
        if NOT_DRAWN_TOKEN in text.lower():
            continue
        for n in flow_step_numbers(text):
            if n not in drawn and n not in missing:
                missing.append(n)
    if not missing:
        return False
    missing.sort()
    return RuleHit(
        offenders=tuple(f"step-{n}" for n in missing),
        reason="undrawn-steps:" + ",".join(str(n) for n in missing),
    )


def _marker_documented(text: str, lines: Sequence[str]) -> bool:
    """True when a Flow / Legend line explains marker ``text``: a step number
    for a numeric marker, else a line opening with the marker and ``.``, ``)``,
    ``:`` or ``=`` (``A. Tier one``, ``B = cache``)."""
    pat = re.compile(r"^\s*" + re.escape(text) + r"\s*[.):=]")
    for line in lines:
        s = str(line)
        if pat.match(s) or (text.isdigit() and int(text) in flow_step_numbers(s)):
            return True
    return False


def _check_node_marker(a: Artifact):
    """node-marker: a node or container marker that is over-long, duplicated, or
    explained by no Flow / Legend line (WARNING, both classes).

    1.22.0 (FB-41, FB-57, FB-63). A marker disc on a node or a container is
    opt-in; the reader needs the same key an edge marker has. Reasons:
    ``too-long:<m,...>`` (more than ``MARKER_MAX_CHARS`` characters),
    ``duplicate:<m,...>`` (one text on two cells, or a number an edge also
    carries as its marker) and ``undocumented:<m,...>`` (no Flow step or
    ``<m>.`` / ``<m> =`` Legend line; skipped when the Flow / Legend were not
    parsed). Offenders are the marker cell ids."""
    if not _is_diagram(a) or not a.node_markers:
        return False
    from rule_engine.diagram_layout import MARKER_MAX_CHARS

    marks = [(c, t.strip()) for c, t in a.node_markers if t.strip()]
    edge_nums = {str(n) for n in _edge_marker_numbers(a)}
    hits: list[RuleHit] = []

    def _hit(kind: str, cells: list[tuple[str, str]]) -> None:
        if cells:
            texts = sorted({t for _c, t in cells})
            hits.append(
                RuleHit(
                    offenders=tuple(sorted(c for c, _t in cells)),
                    reason=f"{kind}:" + ",".join(texts),
                )
            )

    _hit("too-long", [(c, t) for c, t in marks if len(t) > MARKER_MAX_CHARS])
    counts: dict[str, int] = {}
    for _c, t in marks:
        counts[t] = counts.get(t, 0) + 1
    _hit("duplicate", [(c, t) for c, t in marks if counts[t] > 1 or t in edge_nums])
    if a.flow_legend_lines is not None or a.legend_lines is not None:
        lines = [*(a.flow_legend_lines or ())[1:], *(a.legend_lines or ())[1:]]
        _hit("undocumented", [(c, t) for c, t in marks if not _marker_documented(t, lines)])
    if not hits:
        return False
    return hits[0] if len(hits) == 1 else hits


def _check_edge_mode_legend(a: Artifact):
    """edge-mode-legend: an edge mode or the control style no Legend line names
    (WARNING, both classes).

    1.22.0. ``Edge.mode`` relaxes ``edge-direction`` / ``back-edges`` for that
    edge, so the reader must be told what the line means: the Legend (or Flow)
    has to carry the term (``pull``, ``return``, ``loop``, ``control``) as a whole
    word. Skipped when the Legend was not parsed. Offenders are the terms."""
    if not _is_diagram(a) or not a.edge_mode_terms:
        return False
    if a.legend_lines is None and a.flow_legend_lines is None:
        return False
    body = [*(a.legend_lines or ())[1:], *(a.flow_legend_lines or ())[1:]]
    words = {w.casefold() for line in body for w in re.split(r"[^A-Za-z0-9_]+", str(line)) if w}
    missing = [t for t in a.edge_mode_terms if t.casefold() not in words]
    if not missing:
        return False
    return RuleHit(
        offenders=tuple(sorted(missing)), reason="undocumented:" + ",".join(sorted(missing))
    )


def _check_graph_islands(a: Artifact):
    """graph-islands: a landscape split into disconnected islands (WARNING).

    1.10.12 WS5 (C3). A landscape shows how everything relates at once; when
    its connected nodes fall into two or more components (SEP 09: no edge
    between the SEP account and any external band) the reader sees several
    unrelated pictures on one canvas. Nodes with no edge at all are
    ``node-connectivity``'s, and are left out here, as is every
    overlay-marked node (``standby``, ``supporting``). offenders = the nodes
    outside the largest component; reason ``islands:<components>``."""
    if (a.diagram_class or DIAGRAM_CLASS_FLOW).lower() != DIAGRAM_CLASS_LANDSCAPE:
        return False
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    comps = _geo.graph_components(geo)
    # 1.25.0 (FB-HM6-1, opt-in): a component whose every node carries a
    # ``cluster=<name>`` token is a declared supporting cluster, not an island.
    # No token anywhere leaves ``comps`` untouched (default output unchanged).
    styles = geo.node_styles or {}
    comps = [
        c for c in comps if not all(_geo._style_token(styles.get(n, ""), "cluster") for n in c)
    ]
    if len(comps) <= 1:
        return False
    rest = sorted(n for c in comps[1:] for n in c)
    return RuleHit(offenders=tuple(rest), reason=f"islands:{len(comps)}")


def _check_edge_approach(a: Artifact):
    """edge-approach: a route leg is not axis-aligned, or misses its face (WARNING).

    ``orthogonalEdgeStyle`` never draws a diagonal, so an unaligned pair of points
    is a corner **draw.io** chooses — which is how an edge slides along a border or
    grazes a glyph while every waypoint looks deliberate. Measured across the
    corpus before v1.6.0, 30 routed edges had such a leg. See
    ``geometry.check_edge_approach``."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_edge_approach(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason=_first_reason(findings))


def _check_node_connectivity(a: Artifact):
    """node-connectivity: a role-bearing node is drawn with no incident edge (WARNING).

    The audit's headline finding (2026-09-25): each HA landscape drew 34 nodes
    joined by 12 edges, leaving 20 nodes entirely unconnected. Boundary containers
    and overlay-marked nodes (e.g. a ``standby`` passive peer that declares why it
    carries no edges) are exempt — see ``geometry.check_node_connectivity``."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_node_connectivity(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="no-incident-edge")


def _check_supporting_data_edges(a: Artifact):
    """supporting-data-edges: an ``overlay=supporting`` node (an ops /
    observability service declared NOT a data-flow step) carries at least one
    edge with a numbered flow marker (1.13.0, WARNING, both classes). Either the
    node is a real step (drop the overlay) or the edge is not a data flow (drop
    its marker / describe it in a callout). offenders = the node, then the
    numbered edges."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    supporting = sorted(n for n, term in (geo.overlay_nodes or {}).items() if term == "supporting")
    if not supporting:
        return False
    offenders: list[str] = []
    labelled_only = False
    for nid in supporting:
        numbered = []
        labelled = []
        for e in geo.edges:
            if nid not in (e.source, e.target):
                continue
            lab = (e.label or "").strip()
            if re.fullmatch(r"\d+(\s*,\s*\d+)*", lab):
                numbered.append(e.id)
            elif lab and lab.lower() not in ("peering", "callout"):
                labelled.append(e.id)
        if numbered or labelled:
            offenders.extend([nid] + sorted(numbered) + sorted(labelled))
            if labelled and not numbered:
                labelled_only = True
    if not offenders:
        return False
    # 1.13.0 phase 3: a word-labelled edge is also a data edge (09's fabricated
    # CloudWatch -> DynamoDB -> SSM chain); numeric keeps its original reason.
    reason = (
        "supporting-carries-labelled-edge"
        if labelled_only
        and not any(
            re.fullmatch(r"\d+(\s*,\s*\d+)*", (e.label or "").strip())
            for e in geo.edges
            if e.id in offenders
        )
        else "supporting-carries-data-edges"
    )
    return RuleHit(offenders=tuple(dict.fromkeys(offenders)), reason=reason)


def _check_legend_placement(a: Artifact):
    """legend-placement: a Flow/Legend box is not in the right margin (WARNING;
    ERROR on both classes when the box overlaps a node).

    The furniture must sit at least one grid step past the outermost container's
    right edge, clear of the cloud boundaries (diagram-standards → *Reserve the
    right margin for Flow/Legend*). Unenforced before v1.6.0: a clean-room
    install produced an otherwise-clean diagram with both blocks parked in the
    LEFT margin under the external user, while every shipped golden puts them on
    the right.

    1.10.7: a box drawn over any node's icon or caption (``overlaps-node-<id>``)
    is reported as a separate hit with an explicit **ERROR** on both classes —
    a hidden node is a correctness failure, not a placement nit (the quick
    summary's Flow box covered an external consumer right of the account). The
    rule default stays WARNING for the two container conditions. The severity is
    set on the hit rather than via ``reason_escalations``, whose substring match
    would also catch a container whose id merely starts with ``node-``."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_legend_placement(geo)
    if not findings:
        return False
    node = [f for f in findings if f[1].startswith("overlaps-node-")]
    other = [f for f in findings if not f[1].startswith("overlaps-node-")]
    if a.diagram_class in (DIAGRAM_CLASS_SLIDE, DIAGRAM_CLASS_COMPARISON):
        # 1.20.0 (FB-19; comparison panels): a slide pins Flow / Legend wherever the slide layout
        # wants them, so only an overlap is judged, not the right-margin place.
        other = [f for f in other if f[1] != "left-of-diagram-body"]
    hits: list[RuleHit] = []
    if node:
        offenders: list[str] = []
        for box_id, reason in node:
            for value in (box_id, reason[len("overlaps-node-") :]):
                if value not in offenders:
                    offenders.append(value)
        # Boxes first, then the hidden nodes, each once, in order of appearance.
        boxes = [o for o in offenders if o in {b for b, _ in node}]
        hidden = [o for o in offenders if o not in boxes]
        hits.append(
            RuleHit(
                offenders=tuple(boxes + hidden),
                reason=node[0][1],
                severity=Severity.ERROR,
            )
        )
    if other:
        hits.append(RuleHit(offenders=_offender_ids(other), reason=_first_reason(other)))
    return hits


def _stem_of(path_or_stem):
    """Return the comparable stem of a path/stem reference (basename, no ext)."""
    if not path_or_stem:
        return ""
    base = os.path.basename(str(path_or_stem).strip())
    for ext in (".drawio", ".diagram.md", ".md"):
        if base.endswith(ext):
            base = base[: -len(ext)]
            break
    return base


def summary_of_resolves(diagram_path: str, value: str) -> bool:
    """True when ``value`` names a sibling of ``diagram_path`` (same directory).

    Accepted forms: a bare stem (``02-x-summary``), ``<stem>.diagram.md`` or
    ``<stem>.drawio``. A value with a directory part other than ``.`` names a
    file in another folder and does not resolve (shortcut: no cross-folder
    pairs, loosen when a project needs them).
    """
    ref = str(value).strip()
    if not ref or os.path.dirname(ref) not in ("", "."):
        return False
    stem = _stem_of(ref)
    here = os.path.dirname(diagram_path)
    return any(os.path.isfile(os.path.join(here, stem + ext)) for ext in (".diagram.md", ".drawio"))


def _check_unknown_diagram_class(a: Artifact):
    """unknown-diagram-class: the companion's ``diagram_class`` is not flow or
    landscape, so it was read as ``flow`` (WARNING)."""
    if not _is_diagram(a) or not a.unknown_diagram_class:
        return False
    return RuleHit(offenders=(), reason=f"unknown-diagram-class:{a.unknown_diagram_class}")


def _slide_geo(a: Artifact):
    """``(geometry, spec)`` for a slide diagram, else ``None``."""
    if not _is_diagram(a) or a.diagram_class != DIAGRAM_CLASS_SLIDE or a.slide is None:
        return None
    geo = _geometry_of(a)
    return None if geo is None else (geo, a.slide)


def _check_panel_node_count(a: Artifact):
    """panel-node-count: a comparison panel is over its node cap, or the figure
    has fewer than two panels (WARNING, comparison class only).

    A panel is an outermost Boundary container; the cap is
    ``COMPARISON_PANEL_NODE_CAP`` nodes per panel. offenders = the panels over
    the cap; reason ``panel-over-cap:<id>=<n>`` or ``panels-missing:<n>``."""
    if not _is_diagram(a) or a.diagram_class != DIAGRAM_CLASS_COMPARISON:
        return False
    geo = _geometry_of(a)
    if geo is None:
        return False
    counts = panel_node_counts(
        {k: (b.x, b.y, b.w, b.h) for k, b in geo.nodes.items()},
        {k: (b.x, b.y, b.w, b.h) for k, b in geo.containers.items()},
    )
    over = over_cap_panels(counts)
    if over:
        first_id, first_n = over[0]
        return RuleHit(
            offenders=tuple(cid for cid, _ in over),
            reason=f"panel-over-cap:{first_id}={first_n}>{COMPARISON_PANEL_NODE_CAP}",
        )
    populated = [cid for cid, n in counts if n > 0]
    if len(populated) < 2:
        return RuleHit(offenders=(), reason=f"panels-missing:{len(populated)}")
    return False


def _check_slide_config(a: Artifact):
    """slide-config: the companion ``slide:`` block is malformed (WARNING, slide)."""
    if not _is_diagram(a) or a.diagram_class != DIAGRAM_CLASS_SLIDE or not a.slide_errors:
        return False
    return RuleHit(offenders=(), reason="slide-config:" + ",".join(a.slide_errors))


def _check_slide_width(a: Artifact):
    """slide-width: the model is wider than the slide budget (WARNING, slide)."""
    pair = _slide_geo(a)
    if pair is None:
        return False
    from rule_engine.geometry.routes import content_bbox

    geo, spec = pair
    bb = content_bbox(geo)
    if bb is None or bb.w <= spec.max_model_width:
        return False
    return RuleHit(
        offenders=("canvas",), reason=f"slide-width:{int(bb.w)}>{int(spec.max_model_width)}"
    )


def _check_slide_aspect(a: Artifact):
    """slide-aspect: model width / height is outside the slide range (WARNING)."""
    pair = _slide_geo(a)
    if pair is None:
        return False
    from rule_engine.geometry.routes import content_bbox

    geo, spec = pair
    bb = content_bbox(geo)
    if bb is None or bb.h <= 0:
        return False
    ratio = bb.w / bb.h
    lo, hi = spec.aspect
    if lo <= ratio <= hi:
        return False
    return RuleHit(
        offenders=("canvas",),
        reason=f"slide-aspect:{int(bb.w)}x{int(bb.h)}={ratio:.2f}:range-{lo:g}-{hi:g}",
    )


def _check_slide_min_pt(a: Artifact):
    """slide-min-pt: a text prints below the slide's minimum point size (WARNING).

    ``pt = font_px * figure_width_in * 72 / model_width``. Node captions, container
    captions and edge labels are judged against ``min_pt``; the Flow / Legend /
    title text cells against ``furniture_min_pt``. Skipped when the block names
    no ``figure_width_in`` (the scale is unknown)."""
    pair = _slide_geo(a)
    if pair is None or pair[1].figure_width_in is None or not a.style_cells:
        return False
    from rule_engine.geometry.routes import content_bbox
    from rule_engine.text_metrics import font_px_of

    geo, spec = pair
    bb = content_bbox(geo)
    if bb is None or bb.w <= 0 or spec.figure_width_in is None:
        return False
    bad: list[tuple[str, float]] = []
    for cell in a.style_cells:
        if not cell.get("label"):
            continue
        cid = str(cell["id"])
        furniture = cid in geo.text_boxes
        floor = spec.furniture_min_pt if furniture else spec.min_pt
        style = ";".join(f"{k}={v}" for k, v in cell["style"].items())
        pt = pt_for(font_px_of(style), bb.w, spec.figure_width_in)
        if pt < floor:
            bad.append((cid, pt))
    if not bad:
        return False
    worst = min(pt for _, pt in bad)
    return RuleHit(
        offenders=tuple(sorted(cid for cid, _ in bad)), reason=f"slide-min-pt:{worst:.1f}"
    )


def _check_slide_caption_wrap(a: Artifact):
    """slide-caption-wrap: a container caption does not fit its box at its
    font, so it would wrap or run past the border (WARNING, slide; FB-16)."""
    pair = _slide_geo(a)
    if pair is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_container_caption_overflow(pair[0])
    if not findings:
        return False
    return [
        RuleHit(offenders=(cid,), reason=f"slide-caption-wrap:+{over}") for cid, over, _ in findings
    ]


def _readability_geo(a: Artifact):
    """``(geometry, slide spec or None)`` for a ``slide`` or ``topology``
    diagram, else ``None`` (1.23.0 PR A4)."""
    if not _is_diagram(a) or a.diagram_class not in (DIAGRAM_CLASS_SLIDE, DIAGRAM_CLASS_TOPOLOGY):
        return None
    geo = _geometry_of(a)
    if geo is None:
        return None
    return geo, (a.slide if a.diagram_class == DIAGRAM_CLASS_SLIDE else None)


def _check_parallel_edge_min_gap(a: Artifact):
    """parallel-edge-min-gap: two unrelated edges run side by side closer than
    one minimum-size text line over more than 30 px (WARNING; slide, topology).

    The minimum gap is the model font that prints at ``slide.min_pt``
    (``slide.font_px_for``) when the slide block names ``figure_width_in``, else
    24 px. Gaps under two grid steps are ``collinear-edges``. offenders = the
    two edge ids of each pair; reason ``parallel-edge-min-gap:<n>:min-<gap>px<<limit>px``."""
    pair = _readability_geo(a)
    if pair is None:
        return False
    import math

    from rule_engine.geometry.routes import content_bbox
    from rule_engine.geometry.slide_readability import PARALLEL_MIN_GAP, parallel_edge_gaps
    from rule_engine.slide import font_px_for

    geo, spec = pair
    limit = PARALLEL_MIN_GAP
    bb = content_bbox(geo)
    if spec is not None and spec.figure_width_in is not None and bb is not None and bb.w > 0:
        limit = float(math.ceil(font_px_for(spec.min_pt, bb.w, spec.figure_width_in)))
    found = parallel_edge_gaps(geo, limit)
    if not found:
        return False
    worst = min(g for _, _, g in found)
    return RuleHit(
        offenders=tuple(sorted({e for x, y, _ in found for e in (x, y)})),
        reason=f"parallel-edge-min-gap:{len(found)}:min-{worst:g}px<{limit:g}px",
    )


def _check_marker_overlaps_edge_label(a: Artifact):
    """marker-overlaps-edge-label: a marker disc (node / box marker, numbered
    flow marker) overlaps another edge's text label (WARNING; slide, topology).
    offenders = the marker id, then the edge; reason ``marker-overlaps-edge-label:<n>``."""
    pair = _readability_geo(a)
    if pair is None:
        return False
    from rule_engine.geometry.slide_readability import marker_label_overlaps

    found = marker_label_overlaps(pair[0])
    if not found:
        return False
    return RuleHit(
        offenders=tuple(sorted({x for pr in found for x in pr})),
        reason=f"marker-overlaps-edge-label:{len(found)}",
    )


def _check_badge_over_arrowhead(a: Artifact):
    """badge-over-arrowhead: a badge, tag or marker disc sits on the last 12 px
    of an edge route, where the arrowhead is drawn (WARNING; slide, topology).
    offenders = the decoration id, then the edge; reason ``badge-over-arrowhead:<n>``."""
    pair = _readability_geo(a)
    if pair is None:
        return False
    from rule_engine.geometry.slide_readability import badge_over_arrowhead

    found = badge_over_arrowhead(pair[0])
    if not found:
        return False
    return RuleHit(
        offenders=tuple(sorted({x for pr in found for x in pr})),
        reason=f"badge-over-arrowhead:{len(found)}",
    )


def _check_orphan_landscape(a: Artifact) -> bool:
    """orphan-landscape: a landscape diagram has no valid flow-summary cross-link.

    A ``landscape`` diagram must declare ``summary_of`` pointing at a sibling
    ``flow`` summary (the <=12-node overview). A landscape with an empty or
    missing ``summary_of`` is an ERROR — this encodes the "summary + detailed"
    pair as a checked contract rather than a convention (v1.3.0). ``flow``
    diagrams are unaffected.
    """
    if not _is_diagram(a):
        return False
    if (a.diagram_class or DIAGRAM_CLASS_FLOW).lower() != DIAGRAM_CLASS_LANDSCAPE:
        return False
    return not _stem_of(a.summary_of)


def _check_summary_of_unresolved(a: Artifact):
    """summary-of-unresolved: a landscape's ``summary_of`` names no sibling file
    in the diagram's own directory (WARNING). ``rule-engine-draw`` writes a link
    to a summary it does not generate, so this stays advisory."""
    if not _is_diagram(a) or a.summary_of_resolved is not False:
        return False
    return RuleHit(offenders=(), reason=f"summary-of-unresolved:{a.summary_of}")


def _check_overlay_legend_coverage(a: Artifact):
    """overlay-legend-coverage: an overlay marker is not covered by the Legend (WARNING).

    When a diagram carries double-encoded overlay markers (findings / state,
    e.g. "spec-required-not-deployed", "observability-overlay", change markers),
    every marker term must be documented in the Legend. An uncovered marker is a
    WARNING. Diagrams with no overlay markers are unaffected.

    Structural in 1.7.0 (R1.12): overlay markers come from the ``overlay`` style
    key of each cell, and a term is *covered* only when it appears as a **whole
    token** in the structurally-detected Legend lines. The CLI computes
    ``legend_overlay_terms`` by whole-token matching against ``legend_lines``
    (the pre-1.7 check counted the marker's own style occurrences), so the
    predicate reports any marker not present in that covered set, naming the
    uncovered term(s) as the offenders.
    """
    if not _is_diagram(a):
        return False
    if not a.overlay_markers:
        return False
    covered = {str(t).strip().lower() for t in a.legend_overlay_terms}
    uncovered = [
        str(marker) for marker in a.overlay_markers if str(marker).strip().lower() not in covered
    ]
    if not uncovered:
        return False
    # De-duplicate while preserving document order.
    offenders: list[str] = []
    for term in uncovered:
        if term not in offenders:
            offenders.append(term)
    return RuleHit(offenders=tuple(offenders), reason="undocumented-overlay:" + ",".join(offenders))


def _check_emphasis_legend_coverage(a: Artifact):
    """emphasis-legend-coverage: an ``emphasis=`` term (``muted`` / ``highlight``)
    is not explained in the Legend (WARNING, both classes; 1.20.0, FB-23).

    A dimmed or heavily outlined part of a figure means something the reader
    cannot guess. Covered like an overlay term: the term is a whole Legend
    token, or its ``emphasislabel`` equals one whole Legend segment. A diagram
    with no ``emphasis=`` token is unaffected. offenders = the uncovered terms;
    reason ``undocumented-emphasis:<terms>``."""
    if not _is_diagram(a) or not a.emphasis_markers:
        return False
    covered = {str(t).strip().lower() for t in a.legend_emphasis_terms}
    offenders = tuple(
        dict.fromkeys(str(m) for m in a.emphasis_markers if str(m).strip().lower() not in covered)
    )
    if not offenders:
        return False
    return RuleHit(offenders=offenders, reason="undocumented-emphasis:" + ",".join(offenders))


#: A flow diagram holds at most 12 nodes, so at most about 12 steps: the figure a
#: reader follows along one path. Above this the steps are better in the companion.
FLOW_STEPS_ON_CANVAS_MAX = 12


def _check_flow_steps_off_canvas(a: Artifact):
    """flow-steps-off-canvas: a SHORT ``flow`` diagram keeps its Flow steps only
    in the companion (WARNING; 1.20.0, FB-HM-1).

    ``build_diagram(flow_steps="document")`` draws a one-line pointer on the
    canvas and writes the steps to the companion's ``## Flow`` section. That is
    the sanctioned answer for a long list (the capstone landscapes), and
    ``flow-legend`` accepts it for any class, so a flow of six steps could drop
    its steps off the picture with no finding. A reader of the exported figure
    then sees "Steps 1-6: see companion" and no steps. The rule fires when the
    diagram class is ``flow``, the steps were read from the companion
    (``flow_source == "companion"``, a pointer cell or no Flow cell) and there
    are at most :data:`FLOW_STEPS_ON_CANVAS_MAX` of them. A landscape and the
    other classes, a diagram whose steps are drawn, and a long list are
    unaffected; offenders = none, reason ``flow-steps-off-canvas:<n>``."""
    if not _is_diagram(a) or a.flow_source != "companion":
        return False
    if (a.diagram_class or DIAGRAM_CLASS_FLOW).lower() != DIAGRAM_CLASS_FLOW:
        return False
    steps = len({n for line in a.flow_legend_lines or () for n in flow_step_numbers(str(line))})
    if not 1 <= steps <= FLOW_STEPS_ON_CANVAS_MAX:
        return False
    return RuleHit(offenders=(), reason=f"flow-steps-off-canvas:{steps}")


def _check_flow_steps_long(a: Artifact):
    """flow-steps-long: a ``flow`` diagram draws more than
    :data:`FLOW_STEPS_ON_CANVAS_MAX` numbered steps in its on-canvas Flow box
    (WARNING; 1.27.0, research/48).

    The standards ask for a split, a sectioned list, or ``flow_steps='document'``
    once a Flow list passes about twelve steps: one box of 20 lines is more than a
    reader follows in one run. The mirror of ``flow-steps-off-canvas``. Only a
    ``flow`` diagram whose steps sit on the canvas (``flow_source == "canvas"``)
    is judged; a landscape, a companion-held list and a short list are unaffected.
    offenders = none, reason ``flow-steps-long:<n>``."""
    if not _is_diagram(a) or a.flow_source != "canvas":
        return False
    if (a.diagram_class or DIAGRAM_CLASS_FLOW).lower() != DIAGRAM_CLASS_FLOW:
        return False
    steps = len({n for line in a.flow_legend_lines or () for n in flow_step_numbers(str(line))})
    if steps <= FLOW_STEPS_ON_CANVAS_MAX:
        return False
    return RuleHit(offenders=(), reason=f"flow-steps-long:{steps}")


def _check_icon_honesty(a: Artifact):
    """icon-honesty: a node whose icon is a generic fallback in a single-vendor
    diagram (``generic-fallback``), or whose icon belongs to a different vendor
    than the one its label names (``vendor-mismatch``). WARNING, both classes
    (1.22.0, FB-69 / FB-89): a closest icon can be a deliberate choice, so the
    rule never blocks. offenders = the cell ids."""
    if not _is_diagram(a) or _is_c4_diagram(a) or not a.icon_honesty:
        return False
    codes = sorted({str(x).split(":", 1)[1] for x in a.icon_honesty if ":" in str(x)})
    return RuleHit(
        offenders=tuple(str(x).split(":", 1)[0] for x in a.icon_honesty),
        reason="+".join(codes),
    )


def _check_caption_icon_match(a: Artifact):
    """caption-icon-match: a node whose caption names a service its icon does not draw
    (WARNING, both classes; 1.23.0, FB-112). The caption must be one known service name
    (``mappings/service-aliases.yaml``) and the icon must resolve to roles; the rule is silent
    when either side is unknown, and for a node ``icon-honesty`` already reports (a stand-in
    glyph from ``icon-closest.yaml``). offenders = the cell ids; reason
    ``<id>:icon-is:<roles>,caption-names:<roles>`` per node, joined by ``;``."""
    if not _is_diagram(a) or _is_c4_diagram(a) or not a.node_cells:
        return False
    from rule_engine.service_names import caption_roles

    roles_by_cell = _node_roles_by_icon(a, _container_style_providers(a))
    reported = {str(x).split(":", 1)[0] for x in a.icon_honesty or ()}
    offenders: list[str] = []
    reasons: list[str] = []
    for cid, label, _parent in a.node_cells:
        drawn = roles_by_cell.get(cid)
        if not drawn or cid in reported:
            continue
        named = caption_roles(label)
        if named and not drawn & named:
            offenders.append(cid)
            reasons.append(
                f"{cid}:icon-is:{'|'.join(sorted(drawn)[:4])},"
                f"caption-names:{'|'.join(sorted(named)[:4])}"
            )
    if not offenders:
        return False
    return RuleHit(offenders=tuple(offenders), reason=";".join(reasons))


def _check_step_target_drawn(a: Artifact):
    """step-target-drawn: a Flow step names a service (``mappings/service-aliases.yaml``) of
    which the diagram draws no node (WARNING, both classes; 1.23.0, FB-124). A node counts by
    its icon's roles or by the roles its caption names. The reverse of ``flow-step-undrawn``
    (a step with no edge); a context-only step says ``(not drawn)``. Silent when no node
    resolves to a role. offenders = ``step-<N>``; reason ``step-<N>:<term>`` joined by ``;``."""
    if not _is_diagram(a) or _is_c4_diagram(a) or not a.flow_legend_lines or not a.node_cells:
        return False
    from rule_engine.service_names import caption_roles, step_terms

    pool: set[str] = set()
    for roles in _node_roles_by_icon(a, _container_style_providers(a)).values():
        pool |= roles
    for _cid, label, _parent in a.node_cells:
        pool |= caption_roles(label)
        for _name, roles in step_terms(label, prose_only=False):
            pool |= roles
    if not pool:
        return False
    offenders: list[str] = []
    reasons: list[str] = []
    for line in list(a.flow_legend_lines)[1:]:
        text = str(line)
        steps = flow_step_numbers(text)
        if not steps or NOT_DRAWN_TOKEN in text.lower():
            continue
        absent = [name for name, roles in step_terms(text) if not roles & pool]
        if absent:
            offenders.append(f"step-{min(steps)}")
            reasons.extend(f"step-{min(steps)}:{name}" for name in absent)
    if not offenders:
        return False
    return RuleHit(offenders=tuple(offenders), reason=";".join(reasons))


def _check_multi_az_service_duplicated(a: Artifact):
    """multi-az-service-duplicated: a multi-AZ service drawn once per AZ frame, or a zonal
    service drawn outside every AZ frame (WARNING, both classes; 1.23.0, FB-112). Roles come
    from ``mappings/service-scope.yaml`` (load balancer, DNS, CDN, object store and queue
    only; databases and caches are never judged). Silent without AZ frames, on C4, and for a
    node whose icon role is unresolved. offenders = the cell ids; reason joins
    ``multi-az-duplicated:<stem>`` and ``zonal-outside-az`` findings."""
    if not _is_diagram(a) or _is_c4_diagram(a) or not a.node_cells:
        return False
    geo = _geometry_of(a)
    if geo is None or not getattr(geo, "nodes", None) or not geo.container_styles:
        return False
    from rule_engine import geometry as _geo
    from rule_engine import icon_resolver
    from rule_engine.service_scope import multi_az_findings

    providers = _container_style_providers(a)
    mappings: dict[str, Mapping[str, Any]] = {}
    for provider in providers:
        try:
            mappings[provider] = icon_resolver.load_mapping(provider).get("containers") or {}
        except icon_resolver.IconResolverError:
            continue
    az_ids = frozenset(
        cid
        for cid, style in geo.container_styles.items()
        if _geo.classify_container_kinds(style, providers, mappings) == {"availability_domain"}
    )
    roles_by_cell = _node_roles_by_icon(a, providers)
    labels = {cid: label for cid, label, _parent in a.node_cells}
    node_styles = getattr(geo, "node_styles", {}) or {}
    nodes = {
        nid: (roles_by_cell[nid], labels.get(nid, ""), (b.x, b.y, b.w, b.h))
        for nid, b in geo.nodes.items()
        if nid in roles_by_cell
    }
    containers = {cid: (b.x, b.y, b.w, b.h) for cid, b in geo.containers.items()}
    found = multi_az_findings(
        nodes,
        containers,
        az_ids,
        external=lambda nid: _geo._style_token(node_styles.get(nid, ""), "external") == "1",
    )
    if not found:
        return False
    return RuleHit(
        offenders=tuple(dict.fromkeys(n for n, _r in found)),
        reason=";".join(f"{n}:{r}" for n, r in found),
    )


def _check_implausible_flow(a: Artifact):
    """implausible-flow: an edge whose source and target roles match a row of
    ``mappings/flow-deny.yaml`` (WARNING, both classes; 1.23.0, FB-112), such as a load
    balancer straight to an object store. A deny-list: an unresolved role or an unlisted pair
    is silent. offenders = the edge ids; reason ``<edge>:implausible-flow:<src>-><dst>``."""
    if not _is_diagram(a) or _is_c4_diagram(a) or not a.node_cells or not a.edges:
        return False
    from rule_engine.service_scope import implausible_flows

    roles = _node_roles_by_icon(a, _container_style_providers(a))
    labels = {cid: label for cid, label, _parent in a.node_cells}

    def step_text(marker: str) -> str:
        n = int(marker.strip())
        return " ".join(
            str(line) for line in a.flow_legend_lines or () if n in flow_step_numbers(str(line))
        )

    found = implausible_flows(
        [(e.id, e.source, e.target, e.label or "") for e in a.edges if e.id],
        roles,
        labels,
        step_text,
    )
    if not found:
        return False
    return RuleHit(
        offenders=tuple(e for e, _r in found), reason=";".join(f"{e}:{r}" for e, r in found)
    )


def _check_callout_duplicates_flow(a: Artifact):
    """callout-duplicates-flow: a callout restates a Flow step (WARNING; slide, topology;
    1.24.0, FB-126). Token Jaccard >= 0.8 between the callout (or one of its lines) and a Flow
    line, digits and stop words dropped. offenders = the callout ids; reason
    ``<id>:step-<n>`` (``line-<n>`` for a Flow line without a step number)."""
    pair = _readability_geo(a)
    if pair is None or not a.flow_legend_lines:
        return False
    from rule_engine.callout_facts import duplicates_flow

    geo = pair[0]
    lines = [str(x) for x in a.flow_legend_lines]
    found: list[tuple[str, str]] = []
    for cid, text in geo.callout_texts.items():
        for i in duplicates_flow(text, lines):
            nums = sorted(flow_step_numbers(lines[i]))
            found.append((cid, f"step-{nums[0]}" if nums else f"line-{i}"))
    if not found:
        return False
    return RuleHit(
        offenders=tuple(dict.fromkeys(c for c, _r in found)),
        reason=";".join(f"{c}:{r}" for c, r in found),
    )


def _check_callout_anchor_distance(a: Artifact):
    """callout-anchor-distance: a callout sits more than 240 px from the node or container it
    explains (WARNING; slide, topology; 1.24.0, FB-126). The anchor is the ``kiroAnchor`` token
    ``build_diagram(callouts=...)`` writes from ``CalloutSpec.anchor``; a callout without one,
    or whose anchor is not drawn, is skipped. offenders = the callout ids; reason
    ``<id>:anchor-<anchor>:<gap>px``."""
    pair = _readability_geo(a)
    if pair is None or not pair[0].callout_anchors:
        return False
    from rule_engine.callout_facts import ANCHOR_MAX_GAP, box_gap

    geo = pair[0]
    found: list[tuple[str, str]] = []
    for cid, anchor in geo.callout_anchors.items():
        box = geo.text_boxes.get(cid)
        target = geo.nodes.get(anchor) or geo.containers.get(anchor)
        if box is None or target is None:
            continue
        gap = box_gap((box.x, box.y, box.w, box.h), (target.x, target.y, target.w, target.h))
        if gap > ANCHOR_MAX_GAP:
            found.append((cid, f"anchor-{anchor}:{round(gap)}px"))
    if not found:
        return False
    return RuleHit(
        offenders=tuple(c for c, _r in found), reason=";".join(f"{c}:{r}" for c, r in found)
    )


def _check_fact_unsourced(a: Artifact):
    """fact-unsourced: a callout states a year, a ``since <month> <year>`` or a quantified
    figure ("typically 5 s", "under 99.9%") that no row of the companion ``facts:`` block backs
    (WARNING, both classes; 1.24.0, FB-131). Bare numbers, counts and CIDRs are never claims.
    offenders = the callout ids; reason ``<id>:<claim>``."""
    if not _is_diagram(a):
        return False
    geo = _geometry_of(a)
    if geo is None or not geo.callout_texts:
        return False
    from rule_engine.callout_facts import unsourced_claims

    found = [
        (cid, claim)
        for cid, text in geo.callout_texts.items()
        for claim in unsourced_claims(text, a.facts)
    ]
    if not found:
        return False
    return RuleHit(
        offenders=tuple(dict.fromkeys(c for c, _r in found)),
        reason=";".join(f"{c}:{r}" for c, r in found),
    )


def _check_indistinguishable_role_glyphs(a: Artifact):
    """indistinguishable-role-glyphs: two or more different roles on one canvas
    draw the same (or a near-identical, per the mapping's ``glyph_family``)
    glyph with no role badge to tell them apart (WARNING, both classes; 1.14.0,
    RE-FB-002). Bedrock, Bedrock Guardrails and Bedrock Knowledge Bases all
    draw the base Bedrock glyph in AWS pack 07312026, so only their captions
    separate them. ``build_diagram`` draws the mapping's ``badge`` on such a
    node; this rule reports a family where that still leaves two roles
    unbadged. offenders = ``<family>:<role>(<nodes>)|…`` per family."""
    if not _is_diagram(a) or not a.indistinguishable_roles:
        return False
    return RuleHit(offenders=tuple(a.indistinguishable_roles), reason="look-alike-glyphs")


def _check_overlay_rendered(a: Artifact):
    """overlay-rendered: the Legend and the canvas disagree about an overlay
    (ERROR, both classes; 1.14.0, RE-FB-001).

    Two reasons:

    * ``legend-overlay-not-drawn`` — the Legend DEFINES a shaped overlay term
      (``Dashed red = spec-required-not-deployed``) but no cell on the canvas
      carries it. The diagram claims a marker the reader cannot find, so a
      missing guardrail reads as a deployed service.
    * ``overlay-not-rendered`` — a node carries a shaped overlay term
      (``overlay=<term>``) but has no ``overlayring-<id>`` cell, so the shape
      channel the Legend describes is not drawn.

    The reverse direction (a drawn overlay missing from the Legend) is
    ``overlay-legend-coverage``. offenders = the terms / ``<node>:<term>``."""
    if not _is_diagram(a):
        return False
    hits: list[RuleHit] = []
    declared = a.legend_declared_overlays
    if declared:
        drawn = {str(m).strip().casefold() for m in a.overlay_markers}
        missing = [t for t in declared if str(t).casefold() not in drawn]
        if missing:
            hits.append(RuleHit(offenders=tuple(missing), reason="legend-overlay-not-drawn"))
    if a.unrendered_overlays:
        hits.append(RuleHit(offenders=tuple(a.unrendered_overlays), reason="overlay-not-rendered"))
    if not hits:
        return False
    return hits[0] if len(hits) == 1 else hits


# ---------------------------------------------------------------------------
# New rules (honest-gates 1.7.0, task 10.2)
# ---------------------------------------------------------------------------


def _check_parse_error(a: Artifact):
    """parse-error: the artifact could not be parsed (ERROR, R1.8/R1.9).

    A ``DrawioParseError`` (a file that does not parse as XML, a page that
    cannot be decompressed, a DTD/entity declaration, a parent cycle, …) or a
    geometry-construction exception makes ``cli.parse_artifacts`` hand back an
    Artifact carrying the machine-readable cause string(s) in ``parse_errors``
    instead of silently skipping the geometry rules. This rule fires on a
    non-empty ``parse_errors`` and names the causes as offenders; ``lint()``
    short-circuits every other rule for such an artifact (there is no model to
    evaluate).
    """
    causes = list(a.parse_errors or ())
    if not causes:
        return False
    return RuleHit(offenders=tuple(causes), reason="parse-error")


def _check_edge_endpoint(a: Artifact):
    """edge-endpoint: an edge references a missing/dangling source or target.

    R1.10: the CLI records, per edge, ``missing-source``, ``missing-target``,
    ``dangling-source:<id>`` or ``dangling-target:<id>`` in ``edge_endpoints``.
    An edge with both endpoints resolved contributes nothing. WARNING for
    ``flow``, ERROR for ``landscape`` (the class escalation lives in the
    ``RuleSpec``), matching how the routing-family rules escalate on a dense
    as-built.
    """
    if not _is_diagram(a):
        return False
    endpoints = list(a.edge_endpoints or ())
    if not endpoints:
        return False
    return RuleHit(offenders=tuple(endpoints), reason="broken-edge-endpoint")


def _check_source_format(a: Artifact):
    """source-format: a diagram authored in a non-canonical source (ERROR).

    draw.io is the only publishable diagram source in 1.7.0 (D1, R10.3). A
    ``.puml`` / ``.mmd`` file is discovered by ``--all`` and carries its
    ``source_format`` (``plantuml`` / ``mermaid``); it becomes a diagram
    Artifact with ``is_drawio`` false. This rule fires on any diagram whose
    source format is not ``drawio``, naming the format as the offender.
    """
    if not _is_diagram(a):
        return False
    # Only a discovered source *file* (a ``.puml`` / ``.mmd`` parsed by the CLI,
    # which sets ``is_drawio=False`` and carries the raw ``text``) is judged. A
    # programmatic diagram Artifact keeps the legacy ``source_format="plantuml"``
    # default with no ``text`` and ``is_drawio`` unset, and must not trip this
    # ERROR — that would block every hand-built test artifact.
    if a.is_drawio or a.text is None:
        return False
    fmt = (a.source_format or "").lower()
    if fmt in ("", "drawio"):
        return False
    return RuleHit(offenders=(fmt,), reason=f"non-drawio-source:{fmt}")


# ---------------------------------------------------------------------------
# Edge-hygiene checks (1.10.5, Feature B)
# ---------------------------------------------------------------------------


def _check_marker_collision(a: Artifact):
    """marker-collision: two edge flow-markers render closer than the merge
    threshold and overprint into one number (reason ``markers-overprint``), or a
    marker sits within one grid step of a DIFFERENT edge's line, which strikes
    the number (reason ``marker-on-edge-<id>``, 1.10.7 D37). WARNING on both
    classes. offenders = the marker edges, then the foreign edges, each once.
    Returns a single hit when only one kind is present, a two-element list
    ``[overprint, on_edge]`` when both are."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    hits: list[RuleHit] = []
    findings = _geo.check_marker_collision(geo)
    if findings:
        hits.append(RuleHit(offenders=_offender_ids(findings), reason="markers-overprint"))
    on_edge = _geo.check_marker_on_edge(geo)
    if on_edge:
        ordered: list[str] = []
        for eid in [m for m, _ in on_edge] + [f for _, f in on_edge]:
            if eid not in ordered:
                ordered.append(eid)
        hits.append(RuleHit(offenders=tuple(ordered), reason=f"marker-on-edge-{on_edge[0][1]}"))
    if not hits:
        return False
    return hits[0] if len(hits) == 1 else hits


def _check_edge_crossing_excess(a: Artifact):
    """edge-crossing-excess: the diagram's edge-crossing count exceeds a
    per-diagram cap proportional to the edge count (WARNING). offenders = the
    crossing edge-id pairs."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    import math as _math

    from rule_engine import geometry as _geo

    crossings, n_edges, pairs = _geo.edge_crossing_stats(geo)
    if n_edges == 0:
        return False
    # 1.10.7 hard cap: a LANDSCAPE whose crossings exceed half its routable
    # edges is an ERROR (``geometry.HARD_CROSSING_RATIO``) — its routing has
    # collapsed (the quick landscape: 28 crossings on 28 edges).
    #
    # G34 (1.11.0, FEAT-002): converging-external-datastore / dense-external
    # headroom. A dense as-built that draws many genuine cross-band edges — the
    # account reaching several disjoint external sibling bands, e.g. the SEP
    # cross-cloud landscape where BOTH the Lambda app and the EC2 Syndicate
    # Server reach the MongoDB Atlas band and the account fans out to DIAL /
    # License / sandbox-org bands — unavoidably crosses those cross-band legs in
    # the gap between the account and the bands, and crosses the internal edges
    # each cross-band leg passes on its way out. That is the honest cost of
    # showing every integration on one wall, NOT a collapsed routing, so the hard
    # cap is given extra headroom equal to the number of crossing PAIRS that
    # involve a cross-band edge (``geometry.cross_band_crossing_count``). The
    # relief is CLASS-SCOPED by construction: a diagram with no external sibling
    # bands has no cross-band edge, so the count is 0 and its cap is exactly
    # ``0.5 * E`` as before — every shipped golden and HA landscape is
    # unaffected. An internally-collapsed landscape, whose crossings are
    # internal-only, gets no headroom and still trips the cap.
    hard_cap = _geo.HARD_CROSSING_RATIO * n_edges
    if (a.diagram_class or DIAGRAM_CLASS_FLOW).lower() == DIAGRAM_CLASS_LANDSCAPE:
        hard_cap += _geo.cross_band_crossing_count(geo)
    if (
        a.diagram_class or DIAGRAM_CLASS_FLOW
    ).lower() == DIAGRAM_CLASS_LANDSCAPE and crossings > hard_cap:
        return RuleHit(
            offenders=_offender_ids(pairs),
            reason=f"crossings-over-hard-cap:{crossings}/{n_edges}",
            severity=Severity.ERROR,
        )
    if crossings > _math.ceil(0.25 * n_edges):
        return RuleHit(
            offenders=_offender_ids(pairs),
            reason=f"crossings-over-cap:{crossings}/{n_edges}",
        )
    return False


def _check_edge_pair_double_cross(a: Artifact):
    """edge-pair-double-cross: two edges whose routes cross 2+ times (WARNING).
    offenders = both ids of each pair; reason ``double-cross:<a>x<b>=<n>,...``."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    found = _geo.edge_pair_double_crossings(geo)
    if not found:
        return False
    offenders: list[str] = []
    for i, j, _n in found:
        for eid in (i, j):
            if eid not in offenders:
                offenders.append(eid)
    return RuleHit(
        offenders=tuple(offenders),
        reason="double-cross:" + ",".join(f"{i}x{j}={n}" for i, j, n in found),
    )


def _check_edge_crossing_avoidable(a: Artifact):
    """edge-crossing-avoidable: a crossing a single legal face swap would remove
    (1.10.12 WS3). offenders = the edges whose swap lowers the crossing count;
    reason ``avoidable:<removed>/<crossings>`` (WARNING, both classes)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    crossings, _n_edges, _pairs = _geo.edge_crossing_stats(geo)
    if not crossings:
        return False
    from rule_engine.crossing_repair import avoidable_crossings

    removed, swaps = avoidable_crossings(geo)
    if not removed:
        return False
    return RuleHit(
        offenders=tuple(s.split(" ", 1)[0] for s in swaps),
        reason=f"avoidable:{removed}/{crossings}",
    )


def _check_collinear_edges(a: Artifact):
    """collinear-edges: two unrelated edges whose parallel legs sit under two
    grid steps apart with overlapping extents read as one line (1.10.12 WS8,
    defect C5). offenders = the two edge ids of each pair; reason
    ``collinear:<pairs>`` (WARNING, both classes). The same
    ``geometry.collinear_edge_pairs`` the ``col`` metric and the engine's
    collinear-shift pass use, so what lint flags is what the engine tries to
    separate."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.collinear_edge_findings(geo)
    long_runs = _geo.fan_trunk_long_runs(geo)
    if not findings and not long_runs:
        return False
    # 1.13.0: the reason names each kind with its pair count; an
    # ``end-to-end-merge`` (two unrelated edges reading as ONE continuous line)
    # is an ERROR on a landscape, carried on its own hit.
    merge = [f for f in findings if f[2] == "end-to-end-merge"]
    cross = [f for f in findings if f[2] == "cross-source-overlap"]
    rest = [f for f in findings if f[2] not in ("end-to-end-merge", "cross-source-overlap")]
    hits: list[RuleHit] = []
    if cross:
        # 1.14.0 (RE-FB-003): two edges with a different source AND target that
        # share a stretch of one line make the feeding source ambiguous: ERROR.
        hits.append(
            RuleHit(
                offenders=tuple(eid for a_, b_, _k in cross for eid in (a_, b_)),
                reason=f"cross-source-overlap:{len(cross)}",
                severity=Severity.ERROR,
            )
        )
    if merge:
        hits.append(
            RuleHit(
                offenders=tuple(eid for a_, b_, _k in merge for eid in (a_, b_)),
                reason=f"end-to-end-merge:{len(merge)}",
                severity=(
                    Severity.ERROR
                    if (a.diagram_class or DIAGRAM_CLASS_FLOW).lower() == DIAGRAM_CLASS_LANDSCAPE
                    else None
                ),
            )
        )
    if rest:
        kinds = sorted({k for _a, _b, k in rest}, key=lambda k: (k != "collinear", k))
        counts = ",".join(f"{k}:{sum(1 for f in rest if f[2] == k)}" for k in kinds)
        hits.append(
            RuleHit(
                offenders=tuple(eid for a_, b_, _k in rest for eid in (a_, b_)),
                reason=counts,
            )
        )
    # FB-HM-12: a same-face fan trunk is exempt above only near the node; sources
    # running side by side for a long stretch read as one line.
    if long_runs:
        hits.append(
            RuleHit(
                offenders=tuple(eid for a_, b_, _r in long_runs for eid in (a_, b_)),
                reason=f"fan-trunk-long:{len(long_runs)}",
            )
        )
    return hits[0] if len(hits) == 1 else hits


def _check_marker_label_collision(a: Artifact):
    """marker-label-collision: a numbered flow-marker renders on a node caption
    (``marker-on-caption``) or on a node icon (``marker-on-icon``, 1.10.12 WS7)
    and overprints the service name or glyph (WARNING, both classes).
    offenders = the marker edge and the node it sits on."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    # ITEM C: ERROR on a network / component / flow diagram (where a numbered
    # flow is read), WARNING on a landscape inventory / other classes.
    sev = Severity.ERROR if _is_network_component_or_flow(a) else None
    hits: list[RuleHit] = []
    on_caption = _geo.check_marker_label_collision(geo)
    if on_caption:
        hits.append(
            RuleHit(offenders=_offender_ids(on_caption), reason="marker-on-caption", severity=sev)
        )
    on_icon = _geo.check_marker_icon_collision(geo)
    if on_icon:
        hits.append(
            RuleHit(offenders=_offender_ids(on_icon), reason="marker-on-icon", severity=sev)
        )
    if not hits:
        return False
    return hits[0] if len(hits) == 1 else hits


def _check_marker_on_container_border(a: Artifact):
    """marker-on-container-border: a numbered flow-marker renders within one
    grid step of a Boundary container border and overprints the account / VPC
    frame (WARNING, both classes). The container-border sibling of
    marker-label-collision (a marker on a node caption) and marker-on-icon (a
    marker on a node glyph). offenders = the marker edge and the
    ``<container>.<side>`` it sits on."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    # 1.13.0 phase 3 item 17 (F3): a NON-numeric text edge label on the border is
    # reported under the same rule as a numeric flow-marker (08's `peering` leg
    # label printed on the account border).
    findings = _geo.check_marker_on_container_border(
        geo
    ) + _geo.check_text_label_on_container_border(geo)
    findings = sorted(set(findings))
    if not findings:
        return False
    # ITEM C: ERROR on a network / component / flow diagram, WARNING otherwise.
    sev = Severity.ERROR if _is_network_component_or_flow(a) else None
    return RuleHit(offenders=_offender_ids(findings), reason="marker-on-border", severity=sev)


def _check_marker_on_container_caption(a: Artifact):
    """marker-on-container-caption: a numbered flow-marker renders inside a
    Boundary container's left-aligned caption text and overprints the account /
    VPC / subnet name (1.13.0 phase 3 item 16). The caption sibling of
    marker-on-container-border (box border), marker-label-collision (node
    caption) and marker-on-icon (node glyph). offenders = the marker edge and
    the container id. ERROR on a network / component / flow diagram, WARNING
    otherwise."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_marker_on_container_caption(geo)
    # 1.26.0 (PR-D 1b-D): a text edge label (``read-only``) on a container or
    # group caption is the same defect; it is always a WARNING.
    texts = _geo.check_text_label_on_container_caption(geo)
    if not findings and not texts:
        return False
    sev = Severity.ERROR if findings and _is_network_component_or_flow(a) else None
    return RuleHit(
        offenders=_offender_ids(sorted(set(findings) | set(texts))),
        reason="marker-on-container-caption" if findings else "text-label-on-container-caption",
        severity=sev,
    )


def _check_marker_on_group_border(a: Artifact):
    """marker-on-group-border: a numbered flow-marker renders within
    ``MARKER_BORDER_CLEARANCE`` of a decorative ``flowgroup-*`` / ``bandgroup-*``
    frame (1.13.0, WARNING, both classes). offenders = the marker edge and the
    ``<group>.<side>``."""
    geo = _geometry_of(a)
    if geo is None or not getattr(geo, "group_boxes", None):
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_marker_on_group_border(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason="marker-on-group-border")


def _check_detour_hook(a: Artifact):
    """detour-hook: an edge's routed length far exceeds the manhattan distance
    between its contacts — it loops out and back (WARNING). offenders = the
    edge id."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_detour_hook(geo)
    # FB-HM-13: a contract-forced loop that wraps its endpoints is long because
    # they are far apart, so the ratio test above passes it.
    wraps = _geo.check_route_wraps(geo)
    hits: list[RuleHit] = []
    if findings:
        hits.append(RuleHit(offenders=_offender_ids(findings), reason=_first_reason(findings)))
    if wraps:
        hits.append(RuleHit(offenders=tuple(eid for eid, _r in wraps), reason=_first_reason(wraps)))
    if not hits:
        return False
    return hits[0] if len(hits) == 1 else hits


def _check_container_style_unrecognised(a: Artifact):
    """container-style-unrecognised: a vertex that the container rule does not
    recognise (a recoloured box with no ``kind=`` token) owns labelled children
    by ``parent=``. Its members would be read as top-level nodes and its box as a
    node, silently, so the rule is an ERROR."""
    if not _is_diagram(a) or not a.unrecognised_containers:
        return False
    ids = tuple(a.unrecognised_containers)
    return RuleHit(offenders=ids, reason=f"children-of-non-container:{len(ids)}")


def _check_structural_integrity(a: Artifact):
    """structural-integrity: an edge endpoint resolves to no placeable box, or a
    node carries no geometry (WARNING). A cross-check adapted from the
    awesome-copilot draw.io validator; duplicate ids and parent cycles are
    caught earlier (the single parser dedupes ids; ``absolute_origin`` raises on
    a cycle, surfaced as ``parse-error``)."""
    geo = _geometry_of(a)
    if geo is None:
        return False
    from rule_engine import geometry as _geo

    findings = _geo.check_structural_integrity(geo)
    if not findings:
        return False
    return RuleHit(offenders=_offender_ids(findings), reason=_first_reason(findings))


# ---------------------------------------------------------------------------
# The RULES registry (task 10.1 / R10.1) — the single source of truth
# ---------------------------------------------------------------------------
#
# Each entry pairs a :class:`RuleSpec` (the rule's name, default severity, the
# optional ``landscape`` class escalation, and any ``reason_escalations``) with
# its predicate. Registry order defines the order findings appear in a result.
#
# ``RULE_SEVERITIES`` and ``CLASS_ESCALATIONS`` are derived from this registry
# below, so a rule's severity is declared once, here, rather than in a parallel
# dict plus an ``if landscape:`` branch inside the predicate.
RULES: tuple[tuple[RuleSpec, Callable[[Artifact], _PredicateResult]], ...] = (
    (RuleSpec(RULE_NODE_COUNT, Severity.ERROR), _check_node_count),
    (RuleSpec(RULE_EDGE_LABEL, Severity.WARNING), _check_edge_label),
    (RuleSpec(RULE_NODE_QUOTE, Severity.ERROR), _check_node_quote),
    (RuleSpec(RULE_LEGEND_PRESENT, Severity.ERROR), _check_legend_present),
    (RuleSpec(RULE_COMPANION_DOC, Severity.ERROR), _check_companion_doc),
    (RuleSpec(RULE_FRONTMATTER, Severity.CRITICAL), _check_frontmatter),
    (RuleSpec(RULE_ICON_RESOLVED, Severity.ERROR), _check_icon_resolved),
    # container-style (1.10.7): a Boundary drawn off its provider's declared
    # container colour is an ERROR on both classes (the black AWS account).
    (RuleSpec(RULE_CONTAINER_STYLE, Severity.ERROR), _check_container_style),
    (RuleSpec(RULE_SECRET_SAFETY, Severity.CRITICAL), _check_secret_safety),
    (RuleSpec(RULE_TITLE_VERSIONED, Severity.WARNING), _check_title_versioned),
    (RuleSpec(RULE_MERMAID_TYPE, Severity.WARNING), _check_mermaid_type),
    (RuleSpec(RULE_MIN_FONT_SIZE, Severity.WARNING), _check_min_font_size),
    (RuleSpec(RULE_GRID_ALIGNMENT, Severity.WARNING), _check_grid_alignment),
    # container-padding: WARNING for flow, ERROR for landscape (nested labelled
    # containers are load-bearing on an as-built).
    (
        RuleSpec(RULE_CONTAINER_PADDING, Severity.WARNING, landscape=Severity.ERROR),
        _check_container_padding,
    ),
    # container-dead-space: advisory WARNING on BOTH classes (the mirror of
    # container-padding — a container sized far larger than its children). Never
    # blocks alone; no landscape escalation (placement-and-gates Part C).
    (
        RuleSpec(RULE_CONTAINER_DEAD_SPACE, Severity.WARNING),
        _check_container_dead_space,
    ),
    # Theme 25: canvas-quality — a lint-clean diagram that wastes the canvas or
    # runs a wild aspect. Advisory WARNING on both classes.
    (
        RuleSpec(RULE_CANVAS_QUALITY, Severity.WARNING),
        _check_canvas_quality,
    ),
    # 1.10.12 WS6: container caption wider than its box (WARNING; a hit that
    # prints over a node is an ERROR carried on the hit) and unequal siblings.
    (
        RuleSpec(RULE_CONTAINER_CAPTION_OVERFLOW, Severity.WARNING),
        _check_container_caption_overflow,
    ),
    (
        RuleSpec(RULE_CONTAINER_CAPTION_EMPTY, Severity.WARNING),
        _check_container_caption_empty,
    ),
    (
        RuleSpec(RULE_CONTAINER_CAPTION_STRUCK, Severity.WARNING),
        _check_container_caption_struck,
    ),
    (
        RuleSpec(RULE_SIBLING_SIZE_UNIFORMITY, Severity.WARNING),
        _check_sibling_size_uniformity,
    ),
    # edge-routing: a bare non-orthogonal edge is a WARNING, but a run cutting
    # through an icon it does not connect (``*-through-*``) or into its own
    # target from the wrong side (``pierces-target-*``) is an ERROR on either
    # class. Modelled as reason_escalations so the sync test can read it.
    (
        RuleSpec(
            RULE_EDGE_ROUTING,
            Severity.WARNING,
            reason_escalations={
                "through-": Severity.ERROR,
                "pierces-": Severity.ERROR,
            },
        ),
        _check_edge_routing,
    ),
    (RuleSpec(RULE_NODE_OVERLAP, Severity.WARNING), _check_node_overlap),
    (RuleSpec(RULE_ARROW_STYLE, Severity.WARNING), _check_arrow_style),
    # edge-bidirectional: a double-headed arrow (WARNING, both classes). No
    # landscape escalation — advisory on both, like arrow-style (1.10.0, Part A).
    (RuleSpec(RULE_EDGE_BIDIRECTIONAL, Severity.WARNING), _check_edge_bidirectional),
    # node-label-length: a service-node label longer than the word/char cap
    # (WARNING, both classes). No landscape escalation — advisory on both; the
    # cap is on the icon label only, callouts carry the prose (1.10.0, Part B).
    (RuleSpec(RULE_NODE_LABEL_LENGTH, Severity.WARNING), _check_node_label_length),
    # ip-range: a public IP literal in a Network_Diagram's on-diagram text
    # (WARNING). No landscape escalation — advisory on both; the rule is already
    # scoped to a Network_Diagram (landscape OR a network/infra/deployment
    # diagram_type), so it does not fire on a flow diagram at all (1.10.0, Part C).
    (RuleSpec(RULE_IP_RANGE, Severity.WARNING), _check_ip_range),
    # access-aggregation (1.11.0 WS7): an access diagram not collapsed to its
    # node cap. WARNING for flow, ERROR for landscape (an as-built access view
    # that stays an exploded mesh is a harder failure). Scoped to an access
    # diagram (TypeProfile.lint_profile == access), so byte-inert for every
    # other diagram (Req 7 AC3/AC5).
    (
        RuleSpec(RULE_ACCESS_AGGREGATION, Severity.WARNING, landscape=Severity.ERROR),
        _check_access_aggregation,
    ),
    # data-classification (1.11.0 WS8): a PII data store in a dataflow diagram
    # with no classification marker. WARNING for flow, ERROR for landscape (a
    # dataflow as-built is the audit artifact). Scoped to a dataflow diagram
    # (TypeProfile.lint_profile == dataflow), byte-inert elsewhere (Req 8 AC3/AC4).
    (
        RuleSpec(RULE_DATA_CLASSIFICATION, Severity.WARNING, landscape=Severity.ERROR),
        _check_data_classification,
    ),
    # container-overlap: WARNING for flow, ERROR for landscape (sibling
    # boundaries must not overlap on an as-built).
    (
        RuleSpec(RULE_CONTAINER_OVERLAP, Severity.WARNING, landscape=Severity.ERROR),
        _check_container_overlap,
    ),
    # edge-direction: WARNING for flow, ERROR for landscape (the directional
    # contract is strict on a dense as-built).
    (
        RuleSpec(RULE_EDGE_DIRECTION, Severity.WARNING, landscape=Severity.ERROR),
        _check_edge_direction,
    ),
    (RuleSpec(RULE_TEXT_PADDING, Severity.WARNING), _check_text_padding),
    (RuleSpec(RULE_COMPANION_ELEMENTS, Severity.WARNING), _check_companion_elements),
    (RuleSpec(RULE_NODE_NAMING, Severity.WARNING), _check_node_naming),
    (RuleSpec(RULE_COLOUR_BLIND, Severity.WARNING), _check_colour_blind),
    (RuleSpec(RULE_EDGE_PROTOCOL, Severity.WARNING), _check_edge_protocol),
    (RuleSpec(RULE_EDGE_BENDS, Severity.WARNING), _check_edge_bends),
    (RuleSpec(RULE_BACK_EDGES, Severity.WARNING), _check_back_edges),
    (RuleSpec(RULE_STALE_DIAGRAM, Severity.WARNING), _check_stale_diagram),
    (RuleSpec(RULE_TEXT_CONTRAST, Severity.WARNING), _check_text_contrast),
    (RuleSpec(RULE_LINE_CONTRAST, Severity.ERROR), _check_line_contrast),
    (RuleSpec(RULE_CORRIDOR_SHARING, Severity.WARNING), _check_corridor_sharing),
    # edge-float: WARNING for flow, ERROR for landscape (every edge must pin its
    # contact points on a dense diagram).
    (
        RuleSpec(RULE_EDGE_FLOAT, Severity.WARNING, landscape=Severity.ERROR),
        _check_edge_float,
    ),
    # exit-thirds: WARNING; two exits pinned to the SAME contact point
    # (``exits-identical``) are an ERROR on both classes (1.13.0).
    (
        RuleSpec(
            RULE_EXIT_THIRDS,
            Severity.WARNING,
            reason_escalations={"exits-identical": Severity.ERROR},
        ),
        _check_exit_thirds,
    ),
    # entry-thirds: WARNING for flow, ERROR for landscape (arrivals on one face
    # must stay distinct on a dense diagram).
    (
        RuleSpec(
            RULE_ENTRY_THIRDS,
            Severity.WARNING,
            landscape=Severity.ERROR,
            reason_escalations={"entries-identical": Severity.ERROR},
        ),
        _check_entry_thirds,
    ),
    (RuleSpec(RULE_EDGE_CROSSES_LABEL, Severity.WARNING), _check_edge_crosses_label),
    (
        RuleSpec(RULE_EDGE_CROSSES_CONTAINER_LABEL, Severity.WARNING),
        _check_edge_crosses_container_label,
    ),
    (
        RuleSpec(RULE_EDGE_CROSSES_CONTAINER, Severity.WARNING),
        _check_edge_crosses_container,
    ),
    (
        RuleSpec(RULE_EDGE_ON_CONTAINER_BORDER, Severity.WARNING),
        _check_edge_on_container_border,
    ),
    # Theme 27: a node geometrically inside a Boundary it is not a structural
    # member of. ERROR on landscape (and on a network diagram, escalated in the
    # predicate); WARNING otherwise.
    (
        RuleSpec(RULE_GEOMETRIC_CONTAINMENT, Severity.WARNING, landscape=Severity.ERROR),
        _check_geometric_containment,
    ),
    # scope-placement (1.11.0 ITEM A): a node geometrically inside a boundary
    # stricter than its effective role scope allows. WARNING by default; ERROR
    # on landscape (via RuleSpec) and on a network diagram (escalated in the
    # predicate, which also covers landscape). The geometry companion to the
    # layout() SpecError. Lint-only (NOT in rule_violations / the solver oracle).
    (
        RuleSpec(RULE_SCOPE_PLACEMENT, Severity.WARNING, landscape=Severity.ERROR),
        _check_scope_placement,
    ),
    # deterministic-engine 1.10.6: three advisory routing rules (both classes).
    (
        RuleSpec(RULE_EDGE_ESCAPES_CONTAINER, Severity.WARNING),
        _check_edge_escapes_container,
    ),
    (RuleSpec(RULE_EDGE_CROSSES_LEGEND, Severity.WARNING), _check_edge_crosses_legend),
    # Theme 26: a route must not cross the reserved title band at the top.
    (RuleSpec(RULE_EDGE_CROSSES_TITLE, Severity.WARNING), _check_edge_crosses_title),
    (RuleSpec(RULE_EDGE_JOG, Severity.WARNING), _check_edge_jog),
    (RuleSpec(RULE_LEGEND_PLACEMENT, Severity.WARNING), _check_legend_placement),
    # flow-legend: WARNING; numbered markers whose steps are written NOWHERE
    # (no Flow cell, no companion ``## Flow`` section, 1.13.0) are an ERROR.
    (
        RuleSpec(
            RULE_FLOW_LEGEND,
            Severity.WARNING,
            reason_escalations={"flow-steps-missing": Severity.ERROR},
        ),
        _check_flow_legend,
    ),
    (RuleSpec(RULE_COMPANION_MARKER_REF, Severity.WARNING), _check_companion_marker_ref),
    (RuleSpec(RULE_NODE_CONNECTIVITY, Severity.WARNING), _check_node_connectivity),
    # supporting-data-edges (1.13.0): a supporting node on a numbered flow edge.
    (
        RuleSpec(RULE_SUPPORTING_DATA_EDGES, Severity.WARNING, landscape=Severity.ERROR),
        _check_supporting_data_edges,
    ),
    # 1.10.12 WS5: dropped Flow steps (both classes) and landscape islands.
    (RuleSpec(RULE_FLOW_STEP_UNDRAWN, Severity.WARNING), _check_flow_step_undrawn),
    (RuleSpec(RULE_GRAPH_ISLANDS, Severity.WARNING), _check_graph_islands),
    (RuleSpec(RULE_EDGE_APPROACH, Severity.WARNING), _check_edge_approach),
    (RuleSpec(RULE_ORPHAN_LANDSCAPE, Severity.ERROR), _check_orphan_landscape),
    (RuleSpec(RULE_SUMMARY_OF_UNRESOLVED, Severity.WARNING), _check_summary_of_unresolved),
    (RuleSpec(RULE_UNKNOWN_DIAGRAM_CLASS, Severity.WARNING), _check_unknown_diagram_class),
    (RuleSpec(RULE_PANEL_NODE_COUNT, Severity.WARNING), _check_panel_node_count),
    (RuleSpec(RULE_SLIDE_CONFIG, Severity.WARNING), _check_slide_config),
    (RuleSpec(RULE_SLIDE_WIDTH, Severity.WARNING), _check_slide_width),
    (RuleSpec(RULE_SLIDE_ASPECT, Severity.WARNING), _check_slide_aspect),
    (RuleSpec(RULE_SLIDE_MIN_PT, Severity.WARNING), _check_slide_min_pt),
    (RuleSpec(RULE_SLIDE_CAPTION_WRAP, Severity.WARNING), _check_slide_caption_wrap),
    (RuleSpec(RULE_PARALLEL_EDGE_MIN_GAP, Severity.WARNING), _check_parallel_edge_min_gap),
    (
        RuleSpec(RULE_MARKER_OVERLAPS_EDGE_LABEL, Severity.WARNING),
        _check_marker_overlaps_edge_label,
    ),
    (RuleSpec(RULE_BADGE_OVER_ARROWHEAD, Severity.WARNING), _check_badge_over_arrowhead),
    (
        # 1.14.0 (RE-FB-001): an undocumented overlay is an ERROR — the reader
        # sees a marker the Legend does not explain.
        RuleSpec(RULE_OVERLAY_LEGEND_COVERAGE, Severity.ERROR),
        _check_overlay_legend_coverage,
    ),
    (RuleSpec(RULE_OVERLAY_RENDERED, Severity.ERROR), _check_overlay_rendered),
    (RuleSpec(RULE_EMPHASIS_LEGEND_COVERAGE, Severity.WARNING), _check_emphasis_legend_coverage),
    (RuleSpec(RULE_FLOW_STEPS_OFF_CANVAS, Severity.WARNING), _check_flow_steps_off_canvas),
    (RuleSpec(RULE_FLOW_STEPS_LONG, Severity.WARNING), _check_flow_steps_long),
    (
        RuleSpec(RULE_INDISTINGUISHABLE_ROLE_GLYPHS, Severity.WARNING),
        _check_indistinguishable_role_glyphs,
    ),
    (RuleSpec(RULE_ICON_HONESTY, Severity.WARNING), _check_icon_honesty),
    (RuleSpec(RULE_CAPTION_ICON_MATCH, Severity.WARNING), _check_caption_icon_match),
    (RuleSpec(RULE_STEP_TARGET_DRAWN, Severity.WARNING), _check_step_target_drawn),
    (
        RuleSpec(RULE_MULTI_AZ_SERVICE_DUPLICATED, Severity.WARNING),
        _check_multi_az_service_duplicated,
    ),
    (RuleSpec(RULE_IMPLAUSIBLE_FLOW, Severity.WARNING), _check_implausible_flow),
    (RuleSpec(RULE_CALLOUT_DUPLICATES_FLOW, Severity.WARNING), _check_callout_duplicates_flow),
    (RuleSpec(RULE_CALLOUT_ANCHOR_DISTANCE, Severity.WARNING), _check_callout_anchor_distance),
    (RuleSpec(RULE_FACT_UNSOURCED, Severity.WARNING), _check_fact_unsourced),
    # honest-gates 1.7.0 (task 10.2). ``source-format`` is an ERROR: draw.io is
    # the only publishable diagram source (D1). ``edge-endpoint`` is WARNING for
    # flow, ERROR for landscape (a dense as-built must resolve every endpoint).
    (RuleSpec(RULE_SOURCE_FORMAT, Severity.ERROR), _check_source_format),
    (
        RuleSpec(RULE_EDGE_ENDPOINT, Severity.WARNING, landscape=Severity.ERROR),
        _check_edge_endpoint,
    ),
    # edge-hygiene 1.10.5 (Feature B). Four edge-legibility / structural rules,
    # all WARNING on both classes (advisory — like arrow-style / node-overlap;
    # they never block publication, matching Requirement 7's WARNING contract).
    (RuleSpec(RULE_MARKER_COLLISION, Severity.WARNING), _check_marker_collision),
    # marker-label-collision (1.10.7): a flow-marker on a node caption (WARNING).
    (
        RuleSpec(RULE_MARKER_LABEL_COLLISION, Severity.WARNING),
        _check_marker_label_collision,
    ),
    # marker-on-container-border (FEAT-001 E): a flow-marker on a Boundary
    # border (WARNING, both classes). Lint-only, sibling of
    # marker-label-collision / edge-on-container-border.
    (
        RuleSpec(RULE_MARKER_ON_CONTAINER_BORDER, Severity.WARNING),
        _check_marker_on_container_border,
    ),
    # marker-on-container-caption (1.13.0 phase 3 item 16): a flow-marker on a
    # Boundary container's caption text. Lint-only, sibling of
    # marker-on-container-border; severity escalated by the hit on a
    # network / component / flow diagram.
    (
        RuleSpec(RULE_MARKER_ON_CONTAINER_CAPTION, Severity.WARNING),
        _check_marker_on_container_caption,
    ),
    # edge-crossing-excess: WARNING above ceil(0.25 x E) on both classes; the
    # 1.10.7 landscape hard cap (> 0.5 x E) is an ERROR carried by the hit's own
    # severity, since it depends on the measured ratio, not the class alone.
    (
        RuleSpec(RULE_EDGE_CROSSING_EXCESS, Severity.WARNING),
        _check_edge_crossing_excess,
    ),
    # edge-crossing-avoidable (1.10.12 WS3): WARNING on both classes.
    (
        RuleSpec(RULE_EDGE_CROSSING_AVOIDABLE, Severity.WARNING),
        _check_edge_crossing_avoidable,
    ),
    (
        RuleSpec(RULE_EDGE_PAIR_DOUBLE_CROSS, Severity.WARNING),
        _check_edge_pair_double_cross,
    ),
    # collinear-edges (1.10.12 WS8): WARNING on both classes.
    (
        RuleSpec(RULE_COLLINEAR_EDGES, Severity.WARNING),
        _check_collinear_edges,
    ),
    # marker-on-group-border (1.13.0): a marker on a decorative group frame.
    (
        RuleSpec(RULE_MARKER_ON_GROUP_BORDER, Severity.WARNING),
        _check_marker_on_group_border,
    ),
    (RuleSpec(RULE_DETOUR_HOOK, Severity.WARNING), _check_detour_hook),
    # container-style-unrecognised (1.22.0): ERROR on both classes.
    (
        RuleSpec(RULE_CONTAINER_STYLE_UNRECOGNISED, Severity.ERROR),
        _check_container_style_unrecognised,
    ),
    (
        RuleSpec(RULE_STRUCTURAL_INTEGRITY, Severity.WARNING),
        _check_structural_integrity,
    ),
    # legend-boundary-coverage (1.10.12 WS11): WARNING on both classes.
    (
        RuleSpec(RULE_LEGEND_BOUNDARY_COVERAGE, Severity.WARNING),
        _check_legend_boundary_coverage,
    ),
    # node-marker (1.22.0): WARNING on both classes.
    (RuleSpec(RULE_NODE_MARKER, Severity.WARNING), _check_node_marker),
    # edge-mode-legend (1.22.0): WARNING on both classes.
    (RuleSpec(RULE_EDGE_MODE_LEGEND, Severity.WARNING), _check_edge_mode_legend),
)

# ``parse-error`` is not iterated with the other rules: when it fires, every
# other rule is skipped for that artifact (there is no model to evaluate), so
# ``lint()`` checks it first and short-circuits. Its RuleSpec is declared here so
# its severity is derived into ``RULE_SEVERITIES`` like every other rule.
PARSE_ERROR_SPEC = RuleSpec(RULE_PARSE_ERROR, Severity.ERROR)

# Severity assigned to each rule when its condition holds, DERIVED from the
# RULES registry (authoritative table). ``RULE_SEVERITIES`` is a rule's default
# (flow) severity; ``CLASS_ESCALATIONS`` maps a rule to its ``landscape``
# severity when it differs (used by the diagram-lint.md sync test, R10.1).
RULE_SEVERITIES: dict[str, Severity] = {
    PARSE_ERROR_SPEC.name: PARSE_ERROR_SPEC.default,
    **{spec.name: spec.default for spec, _ in RULES},
}
CLASS_ESCALATIONS: dict[str, Severity] = {
    spec.name: spec.landscape for spec, _ in RULES if spec.landscape is not None
}

# The RuleSpec for each rule, keyed by name, for callers that need the full
# declaration (severity_for, reason_escalations).
RULE_SPECS: dict[str, RuleSpec] = {
    PARSE_ERROR_SPEC.name: PARSE_ERROR_SPEC,
    **{spec.name: spec for spec, _ in RULES},
}


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------

_BLOCKING_SEVERITIES = frozenset({Severity.CRITICAL, Severity.ERROR})


def _as_hits(result: _PredicateResult) -> list[RuleHit]:
    """Normalize a predicate return value into a list of :class:`RuleHit`.

    Accepts a ``RuleHit``, a list of ``RuleHit``, a bare ``True`` (one hit with
    no offenders and the rule's default severity), or an explicit ``Severity``
    (one hit whose severity overrides ``severity_for`` — used by ``node-count``).
    A falsy result never reaches here (the caller skips it).
    """
    if isinstance(result, RuleHit):
        return [result]
    if isinstance(result, Severity):
        return [RuleHit(severity=result)]
    if isinstance(result, list):
        hits: list[RuleHit] = []
        for item in result:
            if isinstance(item, RuleHit):
                hits.append(item)
            elif isinstance(item, Severity):
                hits.append(RuleHit(severity=item))
            else:
                hits.append(RuleHit())
        return hits
    # A bare True (or any other truthy non-hit): one default hit.
    return [RuleHit()]


# ---------------------------------------------------------------------------
# Ruleset-unavailable handling (Requirement 7 AC14)
# ---------------------------------------------------------------------------

# The ruleset location and the ``ruleset-unavailable`` handling moved to
# :mod:`rule_engine.ruleset` in 1.7.0 (task 7.1 / Requirement 10.2), so the
# Lint_CLI and the Contract locate the ruleset the same way and fail closed
# identically. They are re-exported here so existing callers of
# ``linter.find_ruleset`` / ``linter.ruleset_available`` / the constants keep
# working unchanged.
from rule_engine.ruleset import (  # noqa: E402  (re-export after module setup)
    RULESET_RELATIVE_PATH,
    RULESET_UNAVAILABLE_ERROR,
    RulesetUnavailableError,
    find_ruleset,
    require_ruleset,
    ruleset_available,
)


def _blocked_result(reason: str, resolved: str | None) -> dict[str, Any]:
    """Build a fail-closed lint result for the ruleset-unavailable case."""
    return {
        "findings": [],
        "eligible_for_publication": False,
        "error": RULESET_UNAVAILABLE_ERROR,
        "error_detail": reason,
        "ruleset_path": resolved,
    }


def lint_with_ruleset(
    artifact: Any,
    ruleset_path: str | None = None,
    workspace_root: str | None = None,
) -> dict[str, Any]:
    """Ruleset-guarded variant of :func:`lint` (Requirement 7 AC14).

    First confirms the authoritative ``diagram-lint.md`` ruleset is present and
    readable. When it is unavailable, no rules are evaluated: the artifact is
    reported as **blocked from publication** (``eligible_for_publication`` is
    ``False``) and the result carries the ``ruleset-unavailable`` error code.
    When the ruleset is available, this delegates to :func:`lint` and the result
    is identical to calling :func:`lint` directly.

    Returns
    -------
    dict
        On success, the same shape as :func:`lint`. On unavailability,
        ``{"findings": [], "eligible_for_publication": False,
        "error": "ruleset-unavailable", "error_detail": str,
        "ruleset_path": Optional[str]}``.
    """
    resolved = find_ruleset(ruleset_path, workspace_root)
    if resolved is None:
        return _blocked_result(f"ruleset not found at {RULESET_RELATIVE_PATH}", None)
    try:
        with open(resolved, encoding="utf-8") as fh:
            if not fh.read().strip():
                return _blocked_result("ruleset file is empty", resolved)
    except OSError as exc:
        return _blocked_result(f"ruleset could not be read: {exc}", resolved)

    return lint(artifact)


def lint(artifact: Any) -> dict[str, Any]:
    """Evaluate ``artifact`` against every applicable lint rule.

    Parameters
    ----------
    artifact:
        An :class:`Artifact` instance or an equivalent mapping.

    Returns
    -------
    dict
        ``{"findings": [{"rule": str, "severity": str}, ...],
        "eligible_for_publication": bool}``. Eligibility is True if and only if
        there are zero CRITICAL and zero ERROR findings (Requirement 7 AC2–AC3).
    """
    art = _coerce_artifact(artifact)
    diagram_class = getattr(art, "diagram_class", None) or DIAGRAM_CLASS_FLOW

    findings: list[dict[str, Any]] = []

    # parse-error handling (task 10.2 / R1.8, R1.9). An artifact the CLI could
    # not parse carries the cause(s) in ``parse_errors``. For a *diagram* there
    # is no model, so parse-error is the ONLY finding and every other rule is
    # skipped. A *snapshot* that carries a parse-error still has scannable text
    # (an unparsable ``.json`` is scanned as text — task 10.3 / R3.5), so its
    # parse-error is emitted and the remaining rules — chiefly ``secret-safety``
    # — still run: the two findings coexist, exactly as the design requires.
    parse_hit = _check_parse_error(art)
    if parse_hit:
        for hit in _as_hits(parse_hit):
            findings.append(
                {
                    "rule": PARSE_ERROR_SPEC.name,
                    "severity": PARSE_ERROR_SPEC.severity_for(diagram_class, hit.reason).value,
                    "offenders": list(hit.offenders),
                    "reason": hit.reason,
                }
            )
        # A snapshot / in-snapshot artifact with scannable text does not
        # short-circuit — secret-safety must still see the text. Everything
        # else (a diagram with no model, a binary snapshot with no text) does.
        has_scannable_text = _secret_applies(art) and (
            art.text is not None or art.content is not None
        )
        if not has_scannable_text:
            return {
                "findings": findings,
                "eligible_for_publication": False,
                "label": getattr(art, "label", None),
            }

    for spec, predicate in RULES:
        result = predicate(art)
        if not result:
            continue
        # A predicate may return:
        #   * a ``RuleHit`` (or list of hits) carrying offenders + reason;
        #   * a bare ``True`` (use the RuleSpec's severity_for, no offenders); or
        #   * an explicit ``Severity`` (node-count, whose severity depends on the
        #     node count itself, not on the class alone).
        for hit in _as_hits(result):
            reason = hit.reason
            if hit.severity is not None:
                severity = hit.severity
            else:
                severity = spec.severity_for(diagram_class, reason)
            findings.append(
                {
                    "rule": spec.name,
                    "severity": severity.value,
                    "offenders": list(hit.offenders),
                    "reason": reason,
                }
            )

    eligible = not any(Severity(f["severity"]) in _BLOCKING_SEVERITIES for f in findings)

    result_dict: dict[str, Any] = {
        "findings": findings,
        "eligible_for_publication": eligible,
        # Each result carries the artifact's label (``<file>#<page>`` for a
        # multi-page file, else the file path) so the Lint_CLI can name what was
        # evaluated (R1.13). ``None`` for a programmatic artifact with no label.
        "label": getattr(art, "label", None),
    }
    return result_dict


__all__ = [
    "Severity",
    "RuleSpec",
    "RuleHit",
    "RULES",
    "RULE_SPECS",
    "CLASS_ESCALATIONS",
    "Edge",
    "Artifact",
    "lint",
    "lint_with_ruleset",
    "ruleset_available",
    "find_ruleset",
    "require_ruleset",
    "RulesetUnavailableError",
    "RULESET_UNAVAILABLE_ERROR",
    "RULESET_RELATIVE_PATH",
    "RULE_SEVERITIES",
    "REQUIRED_FRONTMATTER_KEYS",
    "MAX_NODES",
    "RULE_NODE_COUNT",
    "RULE_EDGE_LABEL",
    "RULE_NODE_QUOTE",
    "RULE_LEGEND_PRESENT",
    "RULE_COMPANION_DOC",
    "RULE_FRONTMATTER",
    "RULE_ICON_RESOLVED",
    "RULE_SECRET_SAFETY",
    "RULE_MIN_FONT_SIZE",
    "RULE_GRID_ALIGNMENT",
    "RULE_CONTAINER_PADDING",
    "RULE_CONTAINER_DEAD_SPACE",
    "RULE_CANVAS_QUALITY",
    "RULE_EDGE_ROUTING",
    "RULE_NODE_OVERLAP",
    "RULE_ARROW_STYLE",
    "RULE_TITLE_VERSIONED",
    "RULE_MERMAID_TYPE",
    "RULE_ORPHAN_LANDSCAPE",
    "RULE_SUMMARY_OF_UNRESOLVED",
    "RULE_UNKNOWN_DIAGRAM_CLASS",
    "RULE_EMPHASIS_LEGEND_COVERAGE",
    "RULE_FLOW_STEPS_OFF_CANVAS",
    "RULE_OVERLAY_LEGEND_COVERAGE",
    "RULE_OVERLAY_RENDERED",
    "RULE_INDISTINGUISHABLE_ROLE_GLYPHS",
    "RULE_CAPTION_ICON_MATCH",
    "RULE_ICON_HONESTY",
    "RULE_STEP_TARGET_DRAWN",
    "RULE_CONTAINER_OVERLAP",
    "RULE_EDGE_DIRECTION",
    "RULE_TEXT_PADDING",
    "RULE_CORRIDOR_SHARING",
    "RULE_EDGE_FLOAT",
    "RULE_EXIT_THIRDS",
    "RULE_ENTRY_THIRDS",
    "RULE_EDGE_CROSSES_LABEL",
    "RULE_EDGE_CROSSES_CONTAINER_LABEL",
    "RULE_EDGE_CROSSES_CONTAINER",
    "RULE_EDGE_ON_CONTAINER_BORDER",
    "RULE_GEOMETRIC_CONTAINMENT",
    "RULE_SCOPE_PLACEMENT",
    "RULE_EDGE_ESCAPES_CONTAINER",
    "RULE_EDGE_CROSSES_LEGEND",
    "RULE_EDGE_CROSSES_TITLE",
    "RULE_EDGE_JOG",
    "RULE_LEGEND_PLACEMENT",
    "RULE_FLOW_LEGEND",
    "RULE_COMPANION_MARKER_REF",
    "RULE_NODE_CONNECTIVITY",
    "RULE_NODE_MARKER",
    "RULE_EDGE_MODE_LEGEND",
    "RULE_EDGE_APPROACH",
    "RULE_PARSE_ERROR",
    "RULE_EDGE_ENDPOINT",
    "RULE_SOURCE_FORMAT",
    "PARSE_ERROR_SPEC",
    "LANDSCAPE_NODE_WARN",
    "LANDSCAPE_NODE_ERROR",
    "DIAGRAM_CLASS_FLOW",
    "DIAGRAM_CLASS_LANDSCAPE",
]
