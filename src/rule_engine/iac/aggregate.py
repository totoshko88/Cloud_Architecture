"""Collapse many same-shaped resources into one counted node (``--aggregate``).

Resources that have the same native type and the same neighbourhood (the
resources they reference, the resources that feed them and the resources that
reference them) are interchangeable on a diagram: ``aws_instance.web[0]`` to
``aws_instance.web[11]`` behind one subnet and one security group draw as one
``aws_instance.web[0..11] x12`` node. The neighbourhood includes the subnet and
VPC references, so members always share a container.

Nothing disappears: every member is listed in ``failures.json`` as a note with
reason ``aggregated`` and the id of the node that stands for it. The pass is a
pure function of the graph (sorted keys, no set iteration) and runs before the
edges and the topology are derived, so both see the aggregate.

shortcut: one pass, so members whose neighbours are themselves aggregated stay
apart (their raw neighbour ids differ); raise ``--aggregate-min`` or re-run on a
smaller template when that matters.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from rule_engine.iac.limits import IngestError
from rule_engine.iac.model import Diagnostic, IacGraph, IacResource
from rule_engine.iac.typemap import TypeRow

#: Smallest group that is collapsed (``--aggregate-min`` overrides it).
DEFAULT_MIN_SIZE = 3
REASON = "aggregated"
_INDEX_RE = re.compile(r"\[([^\]]*)\]$")
_DIGITS_RE = re.compile(r"(\d+)")


@dataclass(frozen=True)
class Aggregate:
    """One collapsed node: its address and the member addresses it stands for."""

    address: str
    members: tuple[str, ...]


def natural_key(text: str) -> tuple[tuple[int, int, str], ...]:
    """Sort key that orders ``web[2]`` before ``web[10]``."""
    return tuple(
        (0, int(p), "") if p.isdigit() else (1, 0, p) for p in _DIGITS_RE.split(text) if p != ""
    )


def _stem(address: str) -> str:
    return _INDEX_RE.sub("", address)


def _name(members: list[IacResource]) -> str:
    first, last = members[0].address, members[-1].address
    stems = {_stem(m.address) for m in members}
    if len(stems) == 1 and all(_INDEX_RE.search(m.address) for m in members):
        lo, hi = _INDEX_RE.search(first), _INDEX_RE.search(last)
        if lo is not None and hi is not None:
            return f"{_stem(first)}[{lo[1]}..{hi[1]}] x{len(members)}"
    return f"{first} x{len(members)}"


def _referrers(resources: tuple[IacResource, ...]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for res in resources:
        for target in (*res.refs, *res.fed_by):
            found.setdefault(target, []).append(res.address)
    return found


def _groups(graph: IacGraph, rows: Mapping[str, TypeRow], min_size: int) -> list[list[IacResource]]:
    referrers = _referrers(graph.resources)
    buckets: dict[tuple[object, ...], list[IacResource]] = {}
    for res in graph.resources:
        row = rows.get(res.native_type)
        if row is None or row.kind != "role":
            continue
        key = (
            res.native_type,
            res.refs,
            tuple(sorted(res.fed_by)),
            tuple(sorted(referrers.get(res.address, ()))),
        )
        buckets.setdefault(key, []).append(res)
    found = [sorted(b, key=lambda r: natural_key(r.address)) for b in buckets.values()]
    return sorted((g for g in found if len(g) >= min_size), key=lambda g: g[0].address)


def _merge(members: list[IacResource], address: str) -> IacResource:
    common = set(members[0].tags)
    for m in members[1:]:
        common &= set(m.tags)
    digests = "\n".join(sorted(m.config_digest for m in members))
    return IacResource(
        address=address,
        native_type=members[0].native_type,
        tags=tuple(t for t in members[0].tags if t in common),
        config_digest=hashlib.sha256(digests.encode("utf-8")).hexdigest(),
        conditional=any(m.conditional for m in members),
        refs=members[0].refs,
        fed_by=members[0].fed_by,
    )


def _remap(res: IacResource, mapping: Mapping[str, str]) -> IacResource:
    refs = tuple(sorted({mapping.get(r, r) for r in res.refs} - {res.address}))
    fed = tuple(sorted({mapping.get(r, r) for r in res.fed_by} - {res.address}))
    return replace(res, refs=refs, fed_by=fed)


def aggregate(
    graph: IacGraph, rows: Mapping[str, TypeRow], min_size: int = DEFAULT_MIN_SIZE
) -> tuple[IacGraph, tuple[Aggregate, ...]]:
    """Return the graph with each qualifying group replaced by one node, and the groups."""
    if min_size < 2:
        raise IngestError("--aggregate-min must be at least 2")
    groups = _groups(graph, rows, min_size)
    if not groups:
        return graph, ()
    mapping: dict[str, str] = {}
    merged: list[IacResource] = []
    found: list[Aggregate] = []
    notes: list[Diagnostic] = []
    for members in groups:
        merged_res = _merge(members, _name(members))
        merged.append(merged_res)
        found.append(Aggregate(merged_res.address, tuple(m.address for m in members)))
        for m in members:
            mapping[m.address] = merged_res.address
            notes.append(
                Diagnostic(m.address, m.native_type, REASON, f"member of {merged_res.address}")
            )
    kept = [_remap(r, mapping) for r in graph.resources if r.address not in mapping]
    out = sorted([*kept, *(_remap(m, mapping) for m in merged)], key=lambda r: r.address)
    return IacGraph(tuple(out), (*graph.notes, *notes)), tuple(found)
