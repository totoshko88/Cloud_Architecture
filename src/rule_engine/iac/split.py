"""Split a graph that is too big for one landscape into one Snapshot per group.

``rule-engine-ingest --split auto|vpc|module`` keeps the engine's own limit
(``rule-engine-draw`` refuses a landscape of more than 50 nodes with
``SnapshotSplitRequired``) and does what that message asks: one Snapshot per
VPC (or per Terraform module), plus a summary Snapshot with one node per group
and native type, plus ``split-index.json`` that links them. Layout under
``--out``::

    parts/<group>/inventory-...      one Snapshot per group (+ relationships.json,
                                     topology.json with --topology)
    summary/inventory-...            one node per (group, native type), counted
    split-index.json                 parts, summary, edges that cross groups

Each resource, drawn or not, belongs to exactly one part. A resource with no
VPC or module of its own (a bucket, a queue) joins the group of the nearest
neighbour that has one, else the ``shared`` group. Draw the parts as landscapes
and the summary as a ``summary`` (or ``landscape`` when it fits).

shortcut: an edge between two groups is not drawn in either part; it is listed
in ``split-index.json`` and drawn as an edge between summary nodes.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rule_engine import secret_safety
from rule_engine.draw import LANDSCAPE_NODE_ERROR
from rule_engine.iac.edges import derive_edges
from rule_engine.iac.emit import (
    EmitResult,
    Plan,
    _dump,
    _slug,
    build_plan,
    build_topology,
    check_plan,
    check_segment,
    classify,
    write_plan,
)
from rule_engine.iac.limits import IngestError
from rule_engine.iac.model import IacGraph, IacResource
from rule_engine.iac.typemap import TypeRow

MODES = ("auto", "vpc", "module")
SHARED = "shared"
ROOT = "root"
INDEX_NAME = "split-index.json"
_MODULE_RE = re.compile(r"^(module\.[^.\[]+)")


@dataclass(frozen=True)
class SplitResult:
    """What a split run wrote."""

    parts: tuple[tuple[str, EmitResult], ...]
    summary: EmitResult
    index_path: Path
    cross_edges: int
    warnings: tuple[str, ...]


def _neighbours(graph: IacGraph) -> dict[str, list[str]]:
    known = {r.address for r in graph.resources}
    adj: dict[str, set[str]] = {a: set() for a in known}
    for res in graph.resources:
        for other in (*res.refs, *res.fed_by):
            if other in known and other != res.address:
                adj[res.address].add(other)
                adj[other].add(res.address)
    return {a: sorted(n) for a, n in adj.items()}


def _vpc_seed(
    graph: IacGraph, rows: Mapping[str, TypeRow], drawn: list[IacResource]
) -> dict[str, str]:
    text = build_topology(graph, dict(rows), drawn)
    if text is None:
        return {}
    topo = json.loads(text)
    vpc_of = {
        c["id"]: (c["id"] if c["parent"] is None else c["parent"]) for c in topo["containers"]
    }
    by_slug = {_slug(r.address): r.address for r in drawn}
    seed = dict(vpc_of)
    for member in topo["members"]:
        seed[by_slug[member["node"]]] = vpc_of[member["container"]]
    return seed


def _module_seed(graph: IacGraph) -> dict[str, str]:
    seed: dict[str, str] = {}
    for res in graph.resources:
        m = _MODULE_RE.match(res.address)
        seed[res.address] = m[1] if m else ROOT
    return seed


def _spread(graph: IacGraph, seed: dict[str, str]) -> dict[str, str]:
    """Give every resource a group: its seed, else its nearest seeded neighbour's, else shared."""
    adj = _neighbours(graph)
    groups = dict(seed)
    changed = True
    while changed:
        changed = False
        for addr in sorted(a for a in adj if a not in groups):
            found = next((groups[n] for n in adj[addr] if n in groups), None)
            if found is not None:
                groups[addr] = found
                changed = True
    return {r.address: groups.get(r.address, SHARED) for r in graph.resources}


def _fold_empty(groups: dict[str, str], drawn_addrs: set[str]) -> dict[str, str]:
    """A group with no drawn resource cannot be a Snapshot; fold it into one that can."""
    with_drawn = sorted({g for a, g in groups.items() if a in drawn_addrs})
    if not with_drawn:
        return groups
    home = SHARED if SHARED in with_drawn else with_drawn[0]
    return {a: (g if g in with_drawn else home) for a, g in groups.items()}


def group_resources(graph: IacGraph, rows: Mapping[str, TypeRow], mode: str) -> dict[str, str]:
    """``{address: group}`` for every resource, or ``{}`` when the mode finds no two groups."""
    drawn, _ = classify(graph, dict(rows))
    seed = _vpc_seed(graph, rows, drawn) if mode == "vpc" else _module_seed(graph)
    if not seed:
        return {}
    groups = _fold_empty(_spread(graph, seed), {r.address for r in drawn})
    return groups if len(set(groups.values())) >= 2 else {}


def _slugs(names: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in names:
        slug = check_segment(_slug(name), "group")
        if slug in out.values():
            raise IngestError(f"groups collapse to the same folder name {slug!r}")
        out[name] = slug
    return out


def _part_graph(graph: IacGraph, groups: Mapping[str, str], name: str, first: bool) -> IacGraph:
    members = tuple(r for r in graph.resources if groups[r.address] == name)
    notes = tuple(
        n for n in graph.notes if (groups[n.address] == name if n.address in groups else first)
    )
    return IacGraph(members, notes)


def _summary_graph(
    graph: IacGraph, rows: Mapping[str, TypeRow], groups: Mapping[str, str]
) -> IacGraph:
    drawn, _ = classify(graph, dict(rows))
    buckets: dict[tuple[str, str], list[IacResource]] = {}
    for res in drawn:
        buckets.setdefault((groups[res.address], res.native_type), []).append(res)
    name_of: dict[str, str] = {}
    for (group, native), members in sorted(buckets.items()):
        label = f"{group} {native}" + (f" x{len(members)}" if len(members) > 1 else "")
        for m in members:
            name_of[m.address] = label
    refs: dict[str, set[str]] = {n: set() for n in name_of.values()}
    for e in derive_edges({r.address: r for r in graph.resources}, rows):
        a, b = name_of[e.source], name_of[e.target]
        if a != b:
            refs[a].add(b)
    out: list[IacResource] = []
    for (_group, native), members in sorted(buckets.items()):
        label = name_of[members[0].address]
        digest = "\n".join(sorted(m.config_digest for m in members))
        out.append(
            IacResource(
                label,
                native,
                (),
                hashlib.sha256(digest.encode("utf-8")).hexdigest(),
                False,
                tuple(sorted(refs[label])),
            )
        )
    return IacGraph(tuple(sorted(out, key=lambda r: r.address)))


def _choose(graph: IacGraph, rows: Mapping[str, TypeRow], mode: str) -> tuple[str, dict[str, str]]:
    """The mode used and the grouping, or ``("", {})`` when no split is possible."""
    for candidate in ("vpc", "module") if mode == "auto" else (mode,):
        groups = group_resources(graph, rows, candidate)
        if groups:
            return candidate, groups
    return "", {}


def _index(
    graph: IacGraph,
    rows: Mapping[str, TypeRow],
    groups: Mapping[str, str],
    used: str,
    built: list[tuple[str, Plan]],
    slug_of: Mapping[str, str],
    boundary: str,
) -> dict[str, Any]:
    edges = derive_edges({r.address: r for r in graph.resources}, rows)
    cross = [
        {
            "from": groups[e.source],
            "kind": e.kind,
            "source": e.source,
            "target": e.target,
            "to": groups[e.target],
        }
        for e in edges
        if groups[e.source] != groups[e.target]
    ]
    parts = [
        {
            "boundary": f"{boundary}-{slug_of[name]}",
            "drawn": plan.drawn,
            "group": name,
            "path": f"parts/{slug_of[name]}",
        }
        for name, plan in built
    ]
    return {
        "cap": LANDSCAPE_NODE_ERROR,
        "cross_edges": cross,
        "mode": used,
        "parts": parts,
        "summary": {"boundary": f"{boundary}-summary", "path": "summary"},
    }


def _warnings(built: list[tuple[str, Plan]], summary_drawn: int) -> tuple[str, ...]:
    out = [
        f"part {name!r} still has {plan.drawn} nodes; add --aggregate or split further"
        for name, plan in built
        if plan.drawn > LANDSCAPE_NODE_ERROR
    ]
    if summary_drawn > LANDSCAPE_NODE_ERROR:
        out.append(f"the summary has {summary_drawn} nodes, over the landscape cap")
    return tuple(out)


def write_split(
    graph: IacGraph,
    rows: Mapping[str, TypeRow],
    out_dir: Path,
    ids: tuple[str, str, str],
    topology: bool,
    source: str,
    provider: str,
    mode: str,
) -> SplitResult | None:
    """Write the parts, the summary and the index; ``None`` when ``auto`` finds nothing to split.

    ``ids`` is ``(boundary, region, stamp)``. ``auto`` splits only above the
    landscape node cap; ``vpc`` and ``module`` split whenever they find two groups.
    Every plan is built and checked for secrets before the first file is written.
    """
    if mode not in MODES:
        raise IngestError(f"--split must be one of {list(MODES)}")
    boundary, region, stamp = ids
    table = dict(rows)
    if mode == "auto" and len(classify(graph, table)[0]) <= LANDSCAPE_NODE_ERROR:
        return None
    used, groups = _choose(graph, table, mode)
    if not groups:
        if mode == "auto":
            return None
        raise IngestError(f"--split {mode} finds fewer than two groups; nothing to split")
    names = sorted(set(groups.values()))
    slug_of = _slugs(names)
    built: list[tuple[str, Plan]] = []
    for i, name in enumerate(names):
        part = _part_graph(graph, groups, name, i == 0)
        bid = f"{boundary}-{slug_of[name]}"
        built.append(
            (name, build_plan(part, table, bid, region, stamp, topology, source, provider))
        )
    sid = f"{boundary}-summary"
    summary_plan = build_plan(
        _summary_graph(graph, table, groups), table, sid, region, stamp, False, source, provider
    )
    for _, plan in built:
        check_plan(plan)
    check_plan(summary_plan)
    index_doc = _index(graph, table, groups, used, built, slug_of, boundary)
    if secret_safety.find_secrets(index_doc):
        raise IngestError(f"refusing to write {INDEX_NAME}: secret-shaped content detected")
    index_path = out_dir / INDEX_NAME
    if (out_dir / "parts").exists() or (out_dir / "summary").exists() or index_path.exists():
        raise IngestError(
            f"{out_dir} already has parts/, summary/ or {INDEX_NAME}; refusing to overwrite"
        )
    written: list[tuple[str, EmitResult]] = []
    for name, plan in built:
        target = out_dir / "parts" / slug_of[name]
        target.mkdir(parents=True)
        bid = f"{boundary}-{slug_of[name]}"
        written.append((name, write_plan(plan, target, bid, region, stamp, provider)))
    (out_dir / "summary").mkdir(parents=True)
    summary = write_plan(summary_plan, out_dir / "summary", sid, region, stamp, provider)
    index_path.write_text(_dump(index_doc), encoding="utf-8", newline="\n")
    return SplitResult(
        tuple(written),
        summary,
        index_path,
        len(index_doc["cross_edges"]),
        _warnings(built, summary_plan.drawn),
    )
