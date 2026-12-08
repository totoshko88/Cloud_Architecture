"""Which references become a drawn edge.

A reference is drawn only when it connects two drawn resources, directly or
through *plumbing* (listener, target group, record set ...). Identity, control
and container resources never carry an edge. Direct edges keep the direction of
the reference (the referencing resource is the source). Edges that pass through
plumbing have no reference direction to trust, so they run from the earlier lane
to the later one (``diagram-standards.md`` lane order) and are skipped between
two resources of the same lane.
"""

from __future__ import annotations

from collections.abc import Mapping

from rule_engine.draw import LANE_OF
from rule_engine.iac.model import IacEdge, IacResource
from rule_engine.iac.typemap import TypeRow
from rule_engine.layout.base import LANES


def _lane_rank(role: str) -> int:
    lane = LANE_OF[role]
    return LANES.index(lane) if lane in LANES else len(LANES)


def _adjacency(resources: Mapping[str, IacResource]) -> dict[str, set[str]]:
    """Undirected reference adjacency over declared resources."""
    adj: dict[str, set[str]] = {name: set() for name in resources}
    for res in resources.values():
        for ref in res.refs:
            if ref in adj:
                adj[res.address].add(ref)
                adj[ref].add(res.address)
    return adj


def _plumbing_clusters(plumbing: set[str], adj: dict[str, set[str]]) -> list[list[str]]:
    """Connected components of plumbing resources (joined through each other)."""
    seen: set[str] = set()
    clusters: list[list[str]] = []
    for start in sorted(plumbing):
        if start in seen:
            continue
        seen.add(start)
        component, stack = [start], [start]
        while stack:
            for nxt in sorted(adj[stack.pop()] & plumbing):
                if nxt not in seen:
                    seen.add(nxt)
                    component.append(nxt)
                    stack.append(nxt)
        clusters.append(sorted(component))
    return clusters


def _through_plumbing(
    cluster: list[str], adj: dict[str, set[str]], role_of: Mapping[str, str]
) -> list[IacEdge]:
    drawn: set[str] = set()
    for member in cluster:
        drawn |= {n for n in adj[member] if n in role_of}
    found: list[IacEdge] = []
    for a in sorted(drawn):
        for b in sorted(drawn):
            if _lane_rank(role_of[a]) < _lane_rank(role_of[b]):
                found.append(IacEdge(a, b, "via-plumbing"))
    return found


def derive_edges(
    resources: Mapping[str, IacResource], rows: Mapping[str, TypeRow]
) -> tuple[IacEdge, ...]:
    """Drawn edges between the drawn (role) resources, sorted and de-duplicated."""
    role_of = {
        name: rows[res.native_type].role
        for name, res in resources.items()
        if res.native_type in rows and rows[res.native_type].kind == "role"
    }
    plumbing = {
        name
        for name, res in resources.items()
        if res.native_type in rows and rows[res.native_type].kind == "plumbing"
    }
    edges: set[IacEdge] = set()
    for name in role_of:
        for ref in resources[name].refs:
            if ref in role_of:
                edges.add(IacEdge(name, ref, "reference"))
    for name in role_of:
        for source in resources[name].fed_by:
            if source in role_of:
                edges.add(IacEdge(source, name, "event"))
    adj = _adjacency(resources)
    for cluster in _plumbing_clusters(plumbing, adj):
        edges.update(_through_plumbing(cluster, adj, role_of))
    chosen: dict[frozenset[str], IacEdge] = {}
    # One edge per pair: an event source wins (its direction is the real one), then
    # whichever direction sorts first.
    for edge in sorted(edges, key=lambda e: (e.kind != "event", e.source, e.target, e.kind)):
        chosen.setdefault(frozenset((edge.source, edge.target)), edge)
    return tuple(sorted(chosen.values(), key=lambda e: (e.source, e.target, e.kind)))
