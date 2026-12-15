"""Per-call planning context: the mutable state of the finishing planners.

The caption-safe, crossing-repair and collinear-shift planners keep work
counters, budgets and result caches while they run. Before 1.15.0 these were
module-level lists and dicts, so a ``layout()`` call could be influenced by an
earlier one in the same process (an exception mid-plan, test order, a reused
xdist worker). They now live on one :class:`PlanContext`, held in a
:class:`contextvars.ContextVar`:

* :func:`plan_scope` pushes a **fresh** context and restores the previous one
  on exit, also when the body raises. ``layout()`` runs inside one, so a nested
  ``layout()`` call (the placement loop, container-edge routing) never reads or
  disturbs the outer call's counters.
* :func:`ensure_scope` joins the active context and only opens a fresh one when
  none is active. The planner entry points use it, so they share the budget of
  the ``layout()`` / ``build_diagram`` run that called them, and a stand-alone
  call (a lint rule, a test) gets a context that dies with the call.
* :func:`current` returns the active context. With no scope active it returns a
  throw-away default context: state written outside a scope is discarded, never
  carried to a later call.

The defaults equal the pre-1.15.0 module-level initial values, and every
counter keeps its old limit, order of evaluation and reset point, so the
planners' output is unchanged.
"""

from __future__ import annotations

import contextvars
import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, ParamSpec, TypeVar

_P = ParamSpec("_P")
_R = TypeVar("_R")

#: Grid step (``geometry.GRID``); repeated here so this module imports nothing.
_GRID = 10

#: G21 per-plan ceiling on ``_find_move`` calls (see ``caption_routing``).
MOVE_EVAL_BUDGET = 20000


@dataclass
class PlanContext:
    """Mutable planner state of one ``layout()`` / finishing run."""

    #: First side-corridor column, in pixels past the source right face. Set by
    #: ``_find_move`` for the duration of one search, then back to two steps.
    corridor_start: int = 2 * _GRID
    #: Remaining ``_find_move`` calls of the current plan (G21).
    move_eval_left: int = MOVE_EVAL_BUDGET
    #: Remaining admissibility tests, or ``None`` outside a budgeted run.
    admissible_left: int | None = None
    #: Edge ids the plan must never move (hand-pinned routes).
    frozen: frozenset[str] = frozenset()
    #: Collinear pairs of the diagram when the current plan started.
    collinear_cap: int = 0
    #: ``caption_routing._ranked`` memo: key -> (geometry, ranked list). The
    #: geometry is held so the ``id()`` in the key cannot be reused while the
    #: entry lives; the dict dies with the context.
    rank_cache: dict[tuple, tuple[Any, list]] = field(default_factory=dict)
    #: Container growth bound in px for the finishing passes, or ``None`` for
    #: the module default (``caption_routing._MAX_GROWTH``). Set by
    #: ``build_diagram(max_container_growth=...)`` around one plan.
    max_growth: int | None = None
    #: 1.23.0 (FB-HM-6, opt-in): run the corner-exit / caption-wrap fallback
    #: for an overloaded source face (``caption_routing._CORNER_EXIT_FALLBACK``)
    #: in this plan. Set by ``build_diagram(corner_exits=True)``.
    corner_exits: bool = False
    #: ``crossing_repair._ranked`` memo, or ``None`` outside a memoised run.
    rank_memo: dict[tuple, tuple[Any, list]] | None = None
    #: ``caption_routing._admissible`` results of this run, keyed by the content
    #: of everything the test reads (never by object identity). The dict dies
    #: with the context, so nothing leaks between specs.
    admissible_cache: dict[tuple, tuple[int, dict] | None] = field(default_factory=dict)
    #: Obstacle-context signature -> small int (insertion order), so a cache key
    #: hashes one int instead of the whole signature.
    admissible_sigs: dict[tuple, int] = field(default_factory=dict)


_VAR: contextvars.ContextVar[PlanContext | None] = contextvars.ContextVar(
    "rule_engine_plan_context", default=None
)


def current() -> PlanContext:
    """The active context, or a throw-away default one when no scope is active."""
    ctx = _VAR.get()
    return ctx if ctx is not None else PlanContext()


@contextmanager
def plan_scope() -> Iterator[PlanContext]:
    """Run the body in a fresh :class:`PlanContext`; restore the previous one."""
    ctx = PlanContext()
    token = _VAR.set(ctx)
    try:
        yield ctx
    finally:
        _VAR.reset(token)


@contextmanager
def ensure_scope() -> Iterator[PlanContext]:
    """Join the active context, or open a fresh one when none is active."""
    ctx = _VAR.get()
    if ctx is not None:
        yield ctx
        return
    with plan_scope() as fresh:
        yield fresh


def fresh_scoped(fn: Callable[_P, _R]) -> Callable[_P, _R]:
    """Decorator: run ``fn`` inside :func:`plan_scope` (``layout()``)."""

    @functools.wraps(fn)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with plan_scope():
            return fn(*args, **kwargs)

    return wrapper


def joined_scoped(fn: Callable[_P, _R]) -> Callable[_P, _R]:
    """Decorator: run ``fn`` inside :func:`ensure_scope` (planner entry points)."""

    @functools.wraps(fn)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with ensure_scope():
            return fn(*args, **kwargs)

    return wrapper
