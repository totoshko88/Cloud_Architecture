"""Lint output must not depend on PYTHONHASHSEED (set iteration order)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SEEDS = ("1", "2", "3")
FIXTURES = sorted(
    p.relative_to(ROOT).as_posix() for p in (ROOT / "tests/fixtures").rglob("*.drawio")
)
EXAMPLES = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "examples").glob("*/01-*.drawio"))
_CODE = "import sys;from rule_engine.cli import main;sys.exit(main())"


def _lint(path: str, seed: str) -> bytes:
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run(
        [sys.executable, "-c", _CODE, "--file", path, "--format", "json", "--today", "2026-12-06"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        check=False,
    )
    return proc.stdout + proc.stderr


def test_fixture_and_example_lists_not_empty() -> None:
    assert FIXTURES and EXAMPLES


@pytest.mark.parametrize("path", FIXTURES + EXAMPLES)
def test_lint_json_identical_across_hash_seeds(path: str) -> None:
    outs = {seed: _lint(path, seed) for seed in SEEDS}
    assert len(set(outs.values())) == 1, f"{path}: lint output differs across PYTHONHASHSEED"
