"""No ``for``/comprehension in ``src`` may iterate a bare set expression.

Iterating ``set(...)``, ``frozenset(...)``, a set literal/comprehension or a
union/intersection of those visits strings in ``PYTHONHASHSEED`` order, so
output order or tie-breaking can differ between processes. Wrap the iterable
in ``sorted(...)`` (or ``dict.fromkeys(...)`` to keep first-seen order).
Membership tests (``x in set(...)``) are not iteration and are not flagged.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
_SET_OPS = (ast.BitOr, ast.BitAnd, ast.Sub, ast.BitXor)


def _is_bare_set(node: ast.expr) -> bool:
    if isinstance(node, ast.Call):
        return isinstance(node.func, ast.Name) and node.func.id in ("set", "frozenset")
    if isinstance(node, (ast.Set, ast.SetComp)):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, _SET_OPS):
        return _is_bare_set(node.left) or _is_bare_set(node.right)
    return False


def _offenders(tree: ast.AST) -> list[int]:
    return [
        n.iter.lineno
        for n in ast.walk(tree)
        if isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)) and _is_bare_set(n.iter)
    ]


def test_scanner_flags_and_spares() -> None:
    assert _offenders(ast.parse("for x in set(a): pass")) == [1]
    assert _offenders(ast.parse("[x for x in set(a) | set(b)]")) == [1]
    assert _offenders(ast.parse("for x in {1, 2}: pass")) == [1]
    assert _offenders(ast.parse("for x in sorted(set(a)): pass")) == []
    assert _offenders(ast.parse("for x in dict.fromkeys(a): pass")) == []
    assert _offenders(ast.parse("y = a in set(b)")) == []


def test_src_never_iterates_a_bare_set() -> None:
    found = [
        f"{p.relative_to(SRC.parent)}:{line}"
        for p in sorted(SRC.rglob("*.py"))
        for line in _offenders(ast.parse(p.read_text(encoding="utf-8")))
    ]
    assert not found, f"iteration over a bare set (hash-seed order): {found}"
