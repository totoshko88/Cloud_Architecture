"""Opt-in automatic ORDER of the south-band groups (1.21.0, consolidated item 2b).

A south band is a stack of captioned groups, each owning one or more
``band_row`` values. Which group sits on which row decides most of the routing
quality of a dense figure: on the 27-node, 25-edge Hypermark target
architecture the declared order lays out with one ERROR
(``edge-crossing-excess``) and 10 of 11 random orders carry two to four.
``order_and_place`` never reorders a band (it permutes slots inside a lane, and
declines at 20 nodes), so until now the author swept the group order by hand.

``DiagramSpec.band_order = "auto"`` (default ``"declared"``, or the
``layout(band_order="auto")`` keyword) runs this search:

1. **Blocks.** Each ``band_groups`` entry is one block that owns its distinct
   ``band_row`` values. Blocks are permuted; every block keeps its own internal
   row shape (gaps included) and the set of rows the band uses is unchanged.
   A block with a pinned member (``pinned`` or ``sub`` set) keeps its declared
   position; the others permute around it.
2. **Proxy ranking.** Every permutation (all ``n!`` when ``n! <= band_order_cap``,
   5040 by default, so up to seven free groups; above it a deterministic
   adjacent-swap / block-move hill climb limited to ``band_order_cap``
   evaluations) is placed (placement only, about 6 ms) and keyed with the
   straight-line :func:`~rule_engine.layout.ordering.proxy_key`
   ``(back-edges, hooks, lines through icons, crossings, length)``, then by the
   permutation tuple, so the ranking is total and independent of hash order.
3. **Full layouts.** The best ``band_order_top_k`` (default 2) are laid out
   through :func:`~rule_engine.layout.pipeline.layout` and measured after the
   ``build_diagram`` finishing passes (about 20 s each on 27 nodes). While none
   of them is error-free, up to :data:`MAX_EXTRA` further candidates are tried in
   rank order. The pick is the smallest ``(errors, crossings, proxy key,
   permutation)``; see :func:`_errors` for what an error is.

The proxy is straight-line, so a proxy-near candidate can still carry an ERROR;
the full layouts are the guard, never the proxy alone.

The choice is reported in ``PlacedDiagram.order_report`` and is frozen by
``PlacedDiagram.spec`` (the returned spec carries the chosen ``band_row``
values and ``band_order="declared"``), so a builder can copy the rows into its
spec and drop the cost of the search.

shortcut: groups must own disjoint ``band_row`` sets within one band, and rows
inside a group are not searched; both are reported as a skip, not an error.
Upgrade when a figure needs groups that share a row."""

from __future__ import annotations

import dataclasses
import itertools
import math
from collections.abc import Callable
from typing import NamedTuple

from .model import DiagramSpec, PlacedDiagram
from .ordering import Finished

#: Default for ``DiagramSpec.band_order_cap``: permutations ranked by the proxy
#: (``7! = 5040``).
DEFAULT_CAP = 5040
#: Default for ``DiagramSpec.band_order_top_k``: candidates laid out in full.
DEFAULT_TOP_K = 2
MODES = ("declared", "auto")

Perm = tuple[int, ...]


class _Plan(NamedTuple):
    """The searchable shape of a spec's band groups."""

    declared: Perm  #: group indices in row order (the order ``band_row`` gives)
    fixed: frozenset[int]  #: group indices that keep their declared position
    rows: dict[int, tuple[int, ...]]  #: group index -> its distinct rows, ascending
    pool: tuple[int, ...]  #: every row the groups use, ascending


def _plan(spec: DiagramSpec) -> tuple[_Plan | None, str]:
    """``(plan, "")`` or ``(None, reason)`` when the band cannot be searched."""
    groups = tuple(getattr(spec, "band_groups", ()) or ())
    if len(groups) < 2:
        return None, "fewer than two band groups"
    by_id = {n.id: n for n in spec.nodes}
    rows: dict[int, set[int]] = {}
    fixed: set[int] = set()
    bands: set[str] = set()
    owner: dict[str, int] = {}
    for gi, (_cap, members) in enumerate(groups):
        for m in members:
            node = by_id.get(m)
            if node is None or node.band is None:
                return None, f"group {gi} member {m!r} is not a band node"
            if m in owner:
                return None, f"node {m!r} is in two band groups"
            owner[m] = gi
            bands.add(node.band)
            rows.setdefault(gi, set()).add(node.band_row)
            if bool(getattr(node, "pinned", False)) or node.sub != 0:
                fixed.add(gi)
    if len(rows) < 2:
        return None, "fewer than two non-empty band groups"
    if len(bands) != 1:
        return None, "band groups span more than one band"
    used = [r for rs in rows.values() for r in rs]
    if len(used) != len(set(used)):
        return None, "band groups share a band_row"
    band = next(iter(bands))
    for n in spec.nodes:
        if n.band == band and n.id not in owner and n.band_row in used:
            return None, f"ungrouped band node {n.id!r} shares a band_row with a group"
    order = tuple(sorted(rows, key=lambda g: (min(rows[g]), g)))
    return (
        _Plan(
            order,
            frozenset(fixed),
            {g: tuple(sorted(rs)) for g, rs in rows.items()},
            tuple(sorted(used)),
        ),
        "",
    )


def apply_band_order(spec: DiagramSpec, perm: Perm) -> DiagramSpec:
    """``spec`` with the band groups stacked in the order ``perm`` (group
    indices, topmost first): each group takes the next of the band's rows, one
    per row it owns, and ``band_order`` is ``"declared"``. Raises
    :class:`ValueError` for a spec :func:`_plan` rejects or a bad ``perm``."""
    plan, why = _plan(spec)
    if plan is None:
        raise ValueError(f"band order is not searchable: {why}")
    if sorted(perm) != sorted(plan.rows):
        raise ValueError(f"perm {perm!r} is not a permutation of the band groups")
    new_row: dict[tuple[int, int], int] = {}
    pool = iter(plan.pool)
    for gi in perm:
        for old in plan.rows[gi]:
            new_row[(gi, old)] = next(pool)
    owner = {m: gi for gi, (_c, ms) in enumerate(spec.band_groups) for m in ms}
    nodes = tuple(
        dataclasses.replace(n, band_row=new_row[(owner[n.id], n.band_row)]) if n.id in owner else n
        for n in spec.nodes
    )
    return dataclasses.replace(spec, nodes=nodes, band_order="declared")


def _free_positions(plan: _Plan) -> list[int]:
    return [i for i, g in enumerate(plan.declared) if g not in plan.fixed]


def _compose(plan: _Plan, free_perm: tuple[int, ...]) -> Perm:
    out = list(plan.declared)
    for pos, g in zip(_free_positions(plan), free_perm, strict=True):
        out[pos] = g
    return tuple(out)


def _neighbours(free: tuple[int, ...]) -> list[tuple[int, ...]]:
    """Adjacent swaps, then single-block moves, in a fixed order."""
    out: list[tuple[int, ...]] = []
    for i in range(len(free) - 1):
        p = list(free)
        p[i], p[i + 1] = p[i + 1], p[i]
        out.append(tuple(p))
    for i in range(len(free)):
        for j in range(len(free)):
            if abs(i - j) > 1:
                p = list(free)
                p.insert(j, p.pop(i))
                out.append(tuple(p))
    return out


def rank(spec: DiagramSpec, cap: int = DEFAULT_CAP) -> list[tuple[tuple[int, ...], Perm]]:
    """``[(proxy key, perm), ...]`` best first, total order ``(key, perm)``.

    Empty when the band is not searchable. All permutations when
    ``n! <= cap``, otherwise a deterministic hill climb of at most ``cap``
    proxy evaluations (see the module docstring)."""
    from .ordering import _evaluate

    plan, _why = _plan(spec)
    if plan is None:
        return []
    base_free = tuple(plan.declared[i] for i in _free_positions(plan))
    seen: dict[Perm, tuple[int, ...]] = {}

    def score(free: tuple[int, ...]) -> None:
        perm = _compose(plan, free)
        if perm in seen:
            return
        key = _evaluate(apply_band_order(spec, perm))
        if key is not None:
            seen[perm] = key

    if math.factorial(len(base_free)) <= cap:
        for free in itertools.permutations(sorted(base_free)):
            score(free)
    else:
        score(base_free)
        current = base_free
        while len(seen) < cap:
            before = len(seen)
            for nb in _neighbours(current):
                if len(seen) >= cap:
                    break
                score(nb)
            best = min(seen, key=lambda p: (seen[p], p))
            nxt = tuple(best[i] for i in _free_positions(plan))
            if nxt == current or len(seen) == before:
                break
            current = nxt
    return sorted(((k, p) for p, k in seen.items()), key=lambda kp: (kp[0], kp[1]))


#: Extra candidates laid out, in rank order, while none of the first
#: ``band_order_top_k`` is error-free (the proxy is straight-line, so the
#: second-best proxy order can carry an ERROR the third does not).
MAX_EXTRA = 2


def _errors(placed: PlacedDiagram, finished: Finished) -> int:
    """ERRORs of a finished candidate: the rule errors of its ``route_cost``
    (``cost[0]``, measured after the ``build_diagram`` finishing passes), any
    layout warning that is neither a ``corridor-sharing`` pair (the repair
    oracle judges the pre-finishing geometry and over-reports it, FB-HM-15) nor
    an ``edge-routing`` one (already in ``cost[0]``), and one for the
    landscape hard cap of ``edge-crossing-excess`` (more than half as many
    finished crossings as edges; the spec does not carry its diagram class, so
    the cap is applied to every band diagram)."""
    other = sum(1 for w in placed.layout_warnings if w.partition(":")[0] not in _OVER_REPORTED)
    hard_cap = 1 if placed.edges and finished.crossings * 2 > len(placed.edges) else 0
    return int(finished.cost[0]) + other + hard_cap


_OVER_REPORTED = frozenset({"corridor-sharing", "edge-routing"})


def choose(
    spec: DiagramSpec,
    run: Callable[[DiagramSpec], PlacedDiagram],
    *,
    cap: int | None = None,
    top_k: int | None = None,
) -> PlacedDiagram:
    """Lay ``spec`` out with its band groups in the best order found.

    ``run`` lays one candidate spec out to a finished diagram (``layout`` with
    ``band_order="declared"``). A spec that cannot be searched is laid out as
    declared, with the reason in ``order_report``."""
    from .ordering import measure_finished

    cap = max(1, cap if cap is not None else getattr(spec, "band_order_cap", DEFAULT_CAP))
    k = max(1, top_k if top_k is not None else getattr(spec, "band_order_top_k", DEFAULT_TOP_K))
    plan, why = _plan(spec)
    ranked = rank(spec, cap) if plan is not None else []
    if plan is None or not ranked:
        placed = run(dataclasses.replace(spec, band_order="declared"))
        return dataclasses.replace(
            placed,
            order_report=(
                f"band-order: auto skipped ({why or 'no placeable order'}); declared order kept",
                *placed.order_report,
            ),
        )
    scored: list[tuple[tuple, PlacedDiagram, Perm, int]] = []
    first_error: Exception | None = None
    for position, (pkey, perm) in enumerate(ranked[: k + MAX_EXTRA], 1):
        if position > k and scored and min(s[0][0] for s in scored) == 0:
            break
        try:
            placed = run(apply_band_order(spec, perm))
        except Exception as exc:  # strict layout() raises LayoutError per candidate
            first_error = first_error or exc
            continue
        finished = measure_finished(placed, finishing=True)
        scored.append(
            ((_errors(placed, finished), finished.crossings, pkey, perm), placed, perm, position)
        )
    if not scored:
        assert first_error is not None
        raise first_error
    key, best, perm, position = min(scored, key=lambda s: s[0])
    caps = [c for c, _m in spec.band_groups]
    declared = list(plan.declared)
    report = (
        f"band-order: auto chose group order {list(perm)} (declared {declared}); "
        f"proxy rank {position} of {len(ranked)} ranked, {len(scored)} laid out in full; "
        f"errors {key[0]}, raw crossings {key[1]}, proxy key {tuple(key[2])}",
        "band-order: freeze with "
        + ", ".join(f"{caps[g]!r} -> rows {list(_rows_of(best.spec, spec, g))}" for g in perm),
    )
    return dataclasses.replace(best, order_report=(*report, *best.order_report))


def _rows_of(chosen: DiagramSpec, original: DiagramSpec, gi: int) -> tuple[int, ...]:
    members = set(original.band_groups[gi][1])
    return tuple(sorted({n.band_row for n in chosen.nodes if n.id in members}))


__all__ = ["DEFAULT_CAP", "DEFAULT_TOP_K", "MODES", "apply_band_order", "choose", "rank"]
