"""Edge helpers for the ``edge-protocol``, ``edge-bends`` and ``edge-back``
checks and the ``stale-diagram`` date test (1.16.0).

Pure functions over :class:`rule_engine.geometry.DiagramGeometry` and plain
values; nothing here reads the clock or the filesystem.

Thresholds are calibrated on the shipped ``examples/**`` (distribution in
``CHANGELOG.md``): the most-bent edge has 4 bends and no example has more than
a third of its edges running against the flow.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date

from rule_engine.geometry.model import DiagramGeometry, _box_inside
from rule_engine.geometry.routes import edge_polyline

#: An edge with more direction changes than this is flagged (shipped max: 4).
MAX_BENDS = 5
#: Back-edges are flagged when there are at least this many ...
MIN_BACK_EDGES = 3
#: ... and they are more than this share of the routable edges (shipped max: 0.29).
MAX_BACK_SHARE = 1 / 3

_AXIS_EPS = 0.5

#: Protocols named in an edge label or its Flow step. Service names that are
#: also words ("DNS", "SQL" in "Azure SQL") are NOT told apart from the protocol:
#: shortcut: a match is a word match, upgrade to a tagged protocol field if the
#: false negatives matter.
PROTOCOLS = (
    "https",
    "http",
    "grpc",
    "sql",
    "tcp",
    "udp",
    "tls",
    "mtls",
    "ssh",
    "sftp",
    "ftp",
    "amqp",
    "mqtt",
    "nfs",
    "smb",
    "jdbc",
    "odbc",
    "rest",
    "graphql",
    "websocket",
    "smtp",
    "ldap",
    "kafka",
    "ipsec",
)
_PROTOCOL_RE = re.compile(r"\b(?:" + "|".join(sorted(set(PROTOCOLS))) + r")\b", re.IGNORECASE)
#: Labels that name the relationship itself, not a data flow.
_EXEMPT_LABELS = ("peering", "callout")
#: An edge label that is only marker numbers (``7``, ``7, 8``, ``7/8``).
_MARKER_LIST_RE = re.compile(r"^[\d\s,/&+-]+$")


#: A Flow step line ``N. <text>`` / ``N) <text>``.
_FLOW_STEP_RE = re.compile(r"^\s*(\d+)\s*[.)]")
#: A Flow line that covers several steps: ``N-M.`` (range, en dash too) or
#: ``N, M, K.`` (list), each closed by ``.`` or ``)``.
_FLOW_MULTI_STEP_RE = re.compile(r"^\s*(\d+)(?:\s*[-\u2013]\s*(\d+)|((?:\s*,\s*\d+)+))\s*[.)]")
#: Cap on a ``N-M`` expansion, so a typo such as ``1-99999999.`` cannot blow up.
_FLOW_RANGE_MAX = 200


def flow_step_numbers(line: str) -> list[int]:
    """Every step number a Flow line covers, ascending.

    ``3. x`` -> ``[3]``; ``3-5. x`` -> ``[3, 4, 5]``; ``3, 5. x`` -> ``[3, 5]``.
    A reversed or oversized range covers nothing, as before; so does a line
    with no leading ``N.`` / ``N)``.
    """
    m = _FLOW_MULTI_STEP_RE.match(line)
    if m:
        lo = int(m.group(1))
        if m.group(2) is not None:
            hi = int(m.group(2))
            if lo <= hi <= lo + _FLOW_RANGE_MAX:
                return list(range(lo, hi + 1))
        else:
            return sorted({lo, *(int(n) for n in re.findall(r"\d+", m.group(3)))})
    m = _FLOW_STEP_RE.match(line)
    return [int(m.group(1))] if m else []


def has_protocol(text: str) -> bool:
    """True when ``text`` names a protocol (word match, case-insensitive)."""
    return bool(_PROTOCOL_RE.search(text or ""))


def crossing_edges(geo: DiagramGeometry) -> list[str]:
    """Ids of node-to-node edges whose endpoints sit in different container sets.

    Containment is geometric (the node box inside the container box), the same
    test ``edge-escapes-container`` uses. A boundary-to-boundary edge (a
    container endpoint) is skipped: it has no node to place."""
    out: list[str] = []
    for e in geo.edges:
        s, t = geo.nodes.get(e.source), geo.nodes.get(e.target)
        if s is None or t is None:
            continue
        in_s = {c for c, b in geo.containers.items() if _box_inside(s, b)}
        in_t = {c for c, b in geo.containers.items() if _box_inside(t, b)}
        if in_s != in_t:
            out.append(e.id)
    return sorted(out)


def node_edges(geo: DiagramGeometry) -> list[str]:
    """Ids of every node-to-node edge (a container endpoint is skipped)."""
    return sorted(e.id for e in geo.edges if e.source in geo.nodes and e.target in geo.nodes)


def missing_protocol(
    geo: DiagramGeometry, flow_lines: Sequence[str] | None, *, all_edges: bool = False
) -> list[str]:
    """Edges whose label and Flow step name no protocol.

    By default only boundary-crossing edges are judged. ``all_edges`` (a C4-like
    diagram, where every container-to-container line is labelled with its
    technology) judges every node-to-node edge."""
    steps: dict[int, str] = {}
    for line in (flow_lines or ())[1:]:
        text = str(line)
        desc = re.sub(r"^\s*[\d\s,\-\u2013]+[.)]\s*", "", text)
        for n in flow_step_numbers(text):
            steps.setdefault(n, desc)
    labels = {e.id: (e.label or "").strip() for e in geo.edges}
    out = []
    for eid in node_edges(geo) if all_edges else crossing_edges(geo):
        label = labels[eid]
        if label.casefold() in _EXEMPT_LABELS:
            continue
        if _MARKER_LIST_RE.match(label) and label[:1].isdigit():
            # A numbered marker (``7`` or ``7, 8``): the Flow step(s) carry the protocol.
            nums = [int(n) for n in re.findall(r"\d+", label)]
            text = f"{label} " + " ".join(steps.get(n, "") for n in nums)
        else:
            text = label
        if not has_protocol(text):
            out.append(eid)
    return out


def bend_count(poly: Sequence[tuple[float, float]]) -> int:
    """Direction changes along a polyline; repeated points and collinear runs
    do not count."""
    pts: list[tuple[float, float]] = []
    for p in poly:
        if not pts or abs(p[0] - pts[-1][0]) > _AXIS_EPS or abs(p[1] - pts[-1][1]) > _AXIS_EPS:
            pts.append(p)
    n = 0
    for a, b, c in zip(pts, pts[1:], pts[2:], strict=False):
        d1 = (b[0] - a[0], b[1] - a[1])
        d2 = (c[0] - b[0], c[1] - b[1])
        if abs(d1[0] * d2[1] - d1[1] * d2[0]) > _AXIS_EPS * _AXIS_EPS:
            n += 1
    return n


def excessive_bends(geo: DiagramGeometry, limit: int = MAX_BENDS) -> list[tuple[str, int]]:
    """``(edge id, bends)`` for edges with more than ``limit`` bends."""
    out = []
    for e in geo.edges:
        n = bend_count(edge_polyline(geo, e))
        if n > limit:
            out.append((e.id, n))
    return sorted(out)


def back_edges(geo: DiagramGeometry, diagram_type: str | None = None) -> tuple[list[str], int]:
    """``(back-edge ids, routable edge count)``.

    A back-edge runs against the flow axis: its target lies wholly left of its
    source, or, in a North-South diagram (network / deployment / infrastructure
    / resilience), wholly above it."""
    north_south = (diagram_type or "").lower() in {
        "network",
        "deployment",
        "infrastructure",
        "resilience",
    }
    back: list[str] = []
    total = 0
    for e in geo.edges:
        s, t = geo.nodes.get(e.source), geo.nodes.get(e.target)
        if s is None or t is None:
            continue
        total += 1
        if e.mode:  # 1.22.0: an opt-in edge mode is not a back-edge
            continue
        if t.right <= s.x or (north_south and t.bottom <= s.y):
            back.append(e.id)
    return sorted(back), total


def excessive_back_edges(
    geo: DiagramGeometry, diagram_type: str | None = None
) -> tuple[list[str], int] | None:
    """The back-edge ids and total when they exceed the calibrated share."""
    back, total = back_edges(geo, diagram_type)
    if len(back) >= MIN_BACK_EDGES and len(back) / max(total, 1) > MAX_BACK_SHARE:
        return back, total
    return None


def is_stale(next_review: str | None, today: str | None) -> bool:
    """True when ``next_review`` (ISO date) is strictly before ``today`` (ISO date).

    Either value missing or not an ISO calendar date gives False: ``frontmatter``
    owns malformed dates, and with no injected clock nothing can be stale."""
    if not next_review or not today:
        return False
    try:
        return date.fromisoformat(str(next_review)) < date.fromisoformat(str(today))
    except ValueError:
        return False


def frontmatter_review_date(fm: Mapping[str, object] | None) -> str | None:
    """``next_review_date`` from companion frontmatter as ``YYYY-MM-DD`` or None.

    YAML loads an unquoted date as a ``date``; both forms are accepted."""
    if not fm:
        return None
    value = fm.get("next_review_date")
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip() if value else None
