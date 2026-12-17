"""Architecture-semantics tables (1.23.0 PR B2, FB-112).

``mappings/service-scope.yaml`` says which roles are zonal and which serve a whole region; the
rule ``multi-az-service-duplicated`` reads it. ``mappings/flow-deny.yaml`` lists source/target
pairs that are not a real flow; the rule ``implausible-flow`` reads it. Both rules are advisory
and silent whenever a node's role is not resolved. The functions here are pure: the linter
supplies the roles, captions, containers and edges it already parsed.

shortcut: only the bundled files are read; a ``mappings/local`` overlay is not merged. Upgrade
when a workspace needs its own tables.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from rule_engine.constants import resolve_bundled_dir
from rule_engine.service_names import caption_stem

__all__ = [
    "DenyRow",
    "implausible_flows",
    "multi_az_findings",
    "service_scope",
]

SCOPE_FILE = "service-scope.yaml"
DENY_FILE = "flow-deny.yaml"

#: ``(x, y, w, h)`` of a node or container.
_Rect = tuple[float, float, float, float]
_WORD_RE = re.compile(r"[0-9a-z]+")


@dataclass(frozen=True)
class DenyRow:
    src: str
    dst: str
    reason: str
    label_words: frozenset[str]


@dataclass(frozen=True)
class _Group:
    roles: frozenset[str]
    names: frozenset[str]


def _read(name: str) -> dict[str, Any]:
    path: Path = resolve_bundled_dir("mappings") / name
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


@lru_cache(maxsize=1)
def service_scope() -> tuple[frozenset[str], frozenset[str]]:
    """``(regional_multi_az, zonal)`` role sets."""
    data = _read(SCOPE_FILE)
    return (
        frozenset(str(r) for r in data.get("regional_multi_az") or ()),
        frozenset(str(r) for r in data.get("zonal") or ()),
    )


@lru_cache(maxsize=1)
def _deny() -> tuple[dict[str, _Group], tuple[DenyRow, ...]]:
    data = _read(DENY_FILE)
    groups = {
        str(k): _Group(
            frozenset(str(r) for r in (v or {}).get("roles") or ()),
            frozenset(str(n).casefold() for n in (v or {}).get("names") or ()),
        )
        for k, v in (data.get("groups") or {}).items()
    }
    rows = tuple(
        DenyRow(
            str(r["src"]),
            str(r["dst"]),
            str(r.get("reason") or ""),
            frozenset(str(w).casefold() for w in r.get("label_words") or ()),
        )
        for r in data.get("deny") or ()
    )
    return groups, rows


def _inside(inner: _Rect, outer: _Rect) -> bool:
    ix, iy, iw, ih = inner
    ox, oy, ow, oh = outer
    return ox <= ix and ix + iw <= ox + ow and oy <= iy and iy + ih <= oy + oh


def _area(r: _Rect) -> float:
    return r[2] * r[3]


def _smallest_holder(box: _Rect, boxes: Mapping[str, _Rect], skip: str = "") -> str | None:
    """The id of the smallest box of ``boxes`` that holds ``box`` (never ``skip``)."""
    best: tuple[float, str] | None = None
    for cid, c in boxes.items():
        if cid != skip and _inside(box, c) and c != box:
            key = (_area(c), cid)
            if best is None or key < best:
                best = key
    return best[1] if best else None


def multi_az_findings(
    nodes: Mapping[str, tuple[frozenset[str], str, _Rect]],
    containers: Mapping[str, _Rect],
    az_ids: frozenset[str],
    external: Callable[[str], bool] = lambda _nid: False,
) -> list[tuple[str, str]]:
    """``(node_id, reason)`` per finding, sorted.

    ``nodes`` maps a node id to ``(roles of its icon, caption, box)``; ``containers`` holds every
    drawn container box; ``az_ids`` names the containers that are availability-zone frames.
    * ``multi-az-duplicated:<stem>``: two or more nodes of one regional role and one caption
      stem sit in different AZ frames of one parent (a copy per AZ of a multi-AZ service).
    * ``zonal-outside-az``: a zonal node sits in no AZ frame while the diagram draws some.
    Silent without AZ frames and for a node whose roles are not all in one table group."""
    if not az_ids:
        return []
    regional, zonal = service_scope()
    az_boxes = {cid: containers[cid] for cid in sorted(az_ids) if cid in containers}
    if not az_boxes:
        return []
    out: list[tuple[str, str]] = []
    buckets: dict[tuple[tuple[str, ...], str, str], dict[str, list[str]]] = {}
    for nid, (roles, label, box) in sorted(nodes.items()):
        if not roles or external(nid):
            continue
        az = _smallest_holder(box, az_boxes)
        if roles <= regional:
            if az is None:
                continue
            parent = _smallest_holder(az_boxes[az], containers, skip=az) or ""
            stem = caption_stem(label)
            if stem:
                key = (tuple(sorted(roles)), stem, parent)
                buckets.setdefault(key, {}).setdefault(az, []).append(nid)
        elif roles <= zonal and az is None:
            out.append((nid, "zonal-outside-az"))
    for (_roles, stem, _parent), members in sorted(buckets.items()):
        if len(members) >= 2:
            for nid in sorted(n for ids in members.values() for n in ids):
                out.append((nid, f"multi-az-duplicated:{stem}"))
    return sorted(set(out))


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD_RE.findall(text.casefold()))


def implausible_flows(
    edges: Sequence[tuple[str, str, str, str]],
    roles: Mapping[str, frozenset[str]],
    labels: Mapping[str, str],
    step_text: Callable[[str], str] = lambda _label: "",
) -> list[tuple[str, str]]:
    """``(edge_id, reason)`` for each edge matching a deny row, once per edge, sorted.

    ``edges`` holds ``(edge id, source id, target id, label)``; ``roles`` the icon roles per
    node; ``labels`` the node captions; ``step_text`` maps a numeric marker to its Flow step.
    Reason: ``implausible-flow:<src>-><dst>``."""
    groups, rows = _deny()

    def member(nid: str, name: str) -> bool:
        g = groups.get(name)
        if g is None:
            return False
        r = roles.get(nid)
        if g.roles and r and r <= g.roles:
            return True
        return bool(g.names and g.names & _words(labels.get(nid, "")))

    out: set[tuple[str, str]] = set()
    for eid, src, dst, label in edges:
        if src == dst:
            continue
        text = label if not label.strip().isdigit() else step_text(label)
        for row in rows:
            if not (member(src, row.src) and member(dst, row.dst)):
                continue
            if row.label_words and not row.label_words & _words(text):
                continue
            out.add((eid, f"implausible-flow:{row.src}->{row.dst}"))
            break
    return sorted(out)
