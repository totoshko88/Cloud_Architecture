"""The finishing planners keep no state between ``layout()`` calls (1.15.0).

Before 1.15.0 the caption-safe, crossing-repair and collinear planners kept
counters, budgets and caches in module-level lists and dicts, so a call could
be influenced by an earlier one in the same process (an exception mid-plan,
test order, a reused xdist worker). The state now lives on a per-call
:class:`rule_engine.plan_context.PlanContext`. These tests pin that:

* cold, warm and after-an-aborted-run results are byte-identical;
* a nested scope does not disturb the outer one;
* the output does not depend on ``PYTHONHASHSEED`` (one subprocess per seed);
* no module-level mutable cache is added to the package without being
  registered in :data:`_ALLOWED_MODULE_STATE` below.
"""

from __future__ import annotations

import ast
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from rule_engine import caption_routing as cr
from rule_engine import crossing_repair as xr
from rule_engine.layout import layout
from rule_engine.layout.repair import _serialize_candidate
from rule_engine.layout_engine import ContainerSpec, DiagramSpec, EdgeSpec, NodeSpec
from rule_engine.plan_context import (
    MOVE_EVAL_BUDGET,
    PlanContext,
    current,
    ensure_scope,
    plan_scope,
)
from tests.test_finishing_budget_1_13_0_fix import _build, _dense_case

_REPO = Path(__file__).resolve().parents[1]


def _spec() -> DiagramSpec:
    """A 11-node fan-out diagram: small enough for a sub-second ``layout()``."""
    nodes = [
        NodeSpec(id="user", role="actor", lane="actors", region="", slot=0),
        NodeSpec(id="alb", role="lb", lane="edge", region="", slot=0),
    ]
    nodes += [
        NodeSpec(id=f"fn{i}", role="serverless_fn", lane="workers", region="", slot=i)
        for i in range(3)
    ]
    nodes += [
        NodeSpec(id=f"q{i}", role="message_queue", lane="async", region="", slot=i)
        for i in range(3)
    ]
    roles = ("object_store", "managed_sql", "secrets_store")
    nodes += [
        NodeSpec(id=f"d{i}", role=r, lane="data", region="", slot=i) for i, r in enumerate(roles)
    ]
    pairs = [
        ("user", "alb"), ("alb", "fn0"), ("alb", "fn1"), ("alb", "fn2"),
        ("fn0", "q0"), ("fn1", "q1"), ("fn2", "q2"),
        ("q0", "d0"), ("q1", "d1"), ("q2", "d2"),
        ("fn0", "d1"), ("fn0", "d2"), ("fn1", "d0"), ("fn2", "d0"),
    ]  # fmt: skip
    edges = tuple(
        EdgeSpec(id=f"e{i}", source=a, target=b, marker=str(i + 1))
        for i, (a, b) in enumerate(pairs)
    )
    return DiagramSpec(
        diagram_id="d",
        diagram_name="d",
        axis="north-south",
        nodes=tuple(nodes),
        edges=edges,
        containers=(
            ContainerSpec(id="acct", kind="account", region="", parent=None, label_key="account"),
        ),
        flow_lines=("Flow",) + tuple(f"{i + 1}. step" for i in range(len(pairs))),
        title="t | 2026-01-01 | v1",
    )


def _run() -> str:
    """``layout()`` of the fan-out spec, then the dense finishing build."""
    laid = _serialize_candidate(layout(_spec()))
    nodes, edges = _dense_case()
    return laid + "\n" + _build(nodes, edges)


def test_default_context_matches_the_pre_refactor_initial_state():
    ctx = PlanContext()
    assert ctx.corridor_start == 2 * cr.GRID
    assert ctx.move_eval_left == MOVE_EVAL_BUDGET == cr._MOVE_EVAL_BUDGET
    assert ctx.admissible_left is None
    assert ctx.frozen == frozenset()
    assert ctx.collinear_cap == 0
    assert ctx.rank_cache == {}
    assert ctx.rank_memo is None


def test_cold_warm_and_after_an_aborted_run_are_byte_identical(monkeypatch):
    cold = _run()
    assert _run() == cold  # warm: same process, nothing reset

    real = xr._ranked_uncached
    calls = {"n": 0}

    def boom(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("injected mid-plan")
        return real(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(xr, "_ranked_uncached", boom)
        with pytest.raises(RuntimeError, match="injected mid-plan"):
            _run()
    assert calls["n"] >= 2, "the injected failure never fired: the abort path is untested"

    assert current().admissible_left is None  # nothing left a budget behind
    assert _run() == cold  # after the abort


def test_aborted_scope_restores_the_previous_context():
    assert current() == PlanContext()
    with pytest.raises(RuntimeError):
        with plan_scope() as ctx:
            ctx.corridor_start = cr.GRID
            ctx.admissible_left = 7
            ctx.rank_cache[("k",)] = (None, [])
            raise RuntimeError("boom")
    assert current() == PlanContext()


def test_nested_scope_does_not_disturb_the_outer_one():
    cold = _run()
    with plan_scope() as outer:
        outer.corridor_start = cr.GRID
        outer.admissible_left = 5
        outer.move_eval_left = 3
        outer.frozen = frozenset({"x"})
        outer.rank_cache[("k",)] = (None, [])
        snapshot = (
            outer.corridor_start,
            outer.admissible_left,
            outer.move_eval_left,
            outer.frozen,
            dict(outer.rank_cache),
        )
        assert _run() == cold  # layout() opens its own fresh scope
        assert (
            outer.corridor_start,
            outer.admissible_left,
            outer.move_eval_left,
            outer.frozen,
            dict(outer.rank_cache),
        ) == snapshot
        assert current() is outer


def test_ensure_scope_joins_and_budget_is_shared():
    with plan_scope() as outer:
        with ensure_scope() as inner:
            assert inner is outer
        with cr.admissible_budget(10):
            assert current().admissible_left == 10
        assert outer.admissible_left is None
    with ensure_scope() as solo:
        assert solo is not outer


_SEED_SCRIPT = """
import hashlib
from tests.test_plan_context import _run
print(hashlib.sha256(_run().encode()).hexdigest())
"""


def test_output_is_identical_under_different_hash_seeds():
    digests = {}
    for seed in ("0", "1", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        env["PYTHONPATH"] = os.pathsep.join([str(_REPO / "src"), str(_REPO)])
        done = subprocess.run(
            [sys.executable, "-c", _SEED_SCRIPT],
            cwd=_REPO,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert done.returncode == 0, done.stderr[-2000:]
        digests[seed] = done.stdout.strip().splitlines()[-1]
    assert len(set(digests.values())) == 1, digests
    # the in-process digest (whatever the seed of this process) agrees too
    assert hashlib.sha256(_run().encode()).hexdigest() == next(iter(digests.values()))


# --------------------------------------------------------------------------- #
# Registry: no unregistered module-level mutable state in the package
# --------------------------------------------------------------------------- #
#: ``(module path under src/rule_engine, name)`` -> why the process-wide state
#: is safe. Anything not listed fails ``test_no_unregistered_module_level_state``.
#: Add the state to ``PlanContext`` instead whenever it depends on a diagram or
#: a budget.
_ALLOWED_MODULE_STATE = {
    ("linter.py", "_ICON_SOURCES_CACHE"): (
        "linter-side cache of a workspace root's icon manifests; read-only after "
        "load and not a layout input"
    ),
}

_MUTATORS = frozenset(
    {"append", "extend", "update", "clear", "pop", "popitem", "add", "remove", "discard"}
    | {"setdefault", "insert", "sort"}
)
_FACTORIES = frozenset({"list", "dict", "set", "defaultdict", "Counter", "OrderedDict", "deque"})


def _module_state(source: str) -> list[tuple[str, int]]:
    """``(name, line)`` of module-level mutable containers that are mutated
    somewhere in the module, plus every name declared with ``global``.

    Pragmatic AST scan, not a proof: it sees ``NAME.append(...)``-style calls,
    ``NAME[k] = v`` / ``NAME[k] += v`` writes and ``global NAME`` statements. A
    mutable table that is only read (a constant lookup) is not state."""
    tree = ast.parse(source)
    mutable: dict[str, int] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        literal = isinstance(
            value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
        )
        factory = (
            isinstance(value, ast.Call)
            and isinstance(value.func, (ast.Name, ast.Attribute))
            and getattr(value.func, "id", getattr(value.func, "attr", "")) in _FACTORIES
        )
        if literal or factory:
            for t in targets:
                if isinstance(t, ast.Name):
                    mutable[t.id] = node.lineno
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            for name in node.names:
                found.setdefault(name, node.lineno)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in mutable
            and node.func.attr in _MUTATORS
        ):
            found.setdefault(node.func.value.id, mutable[node.func.value.id])
        elif isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if (
                    isinstance(t, ast.Subscript)
                    and isinstance(t.value, ast.Name)
                    and t.value.id in mutable
                ):
                    found.setdefault(t.value.id, mutable[t.value.id])
    return sorted(found.items(), key=lambda kv: kv[1])


def test_state_scanner_catches_the_pre_1_15_patterns():
    old = (
        "_BUDGET = [5]\n_CACHE: dict[tuple, int] = {}\n_Q = None\n"
        "def f():\n    global _Q\n    _BUDGET[0] -= 1\n    _CACHE.clear()\n"
    )
    assert {n for n, _ in _module_state(old)} == {"_BUDGET", "_CACHE", "_Q"}
    assert _module_state("TABLE = {'a': 1}\ndef f():\n    return TABLE['a']\n") == []


def test_no_unregistered_module_level_state():
    root = _REPO / "src" / "rule_engine"
    offenders = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        for name, line in _module_state(path.read_text(encoding="utf-8")):
            if (rel, name) not in _ALLOWED_MODULE_STATE:
                offenders.append(f"{rel}:{line} {name}")
    assert not offenders, (
        "module-level mutable state found; move it onto PlanContext "
        "(rule_engine/plan_context.py) or register it with a reason in "
        f"_ALLOWED_MODULE_STATE: {offenders}"
    )
