"""Tracked fixtures and examples must not embed the current engine version.

A committed file holding ``rule_engine.__version__`` goes stale on every
``release.py bump`` and fails a test only after the bump. Keep the version out
of the file: compare against a placeholder and assert the real value separately
(see ``tests/test_lint_format_sarif.py``). Add a path to ``ALLOWED`` only when
the bump rewrites it.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import rule_engine

ROOT = Path(__file__).resolve().parent.parent
SCOPES = ("tests/fixtures", "examples")
ALLOWED: frozenset[str] = frozenset()


def _tracked(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", *SCOPES],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [f for f in out.split("\0") if f]


def find_pinned(root: Path, version: str, files: list[str]) -> list[str]:
    hits = []
    for rel in files:
        if rel in ALLOWED:
            continue
        try:
            text = (root / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if version in text:
            hits.append(rel)
    return hits


def test_no_tracked_fixture_pins_engine_version():
    if not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    hits = find_pinned(ROOT, rule_engine.__version__, _tracked(ROOT))
    assert not hits, (
        f"{hits} embed the engine version {rule_engine.__version__}, which "
        "goes stale on every release bump. Replace it with a placeholder in "
        "the comparison and assert rule_engine.__version__ separately."
    )


def test_find_pinned_detects_and_honours_allowlist(tmp_path):
    (tmp_path / "a.txt").write_text('"version": "9.9.9"', encoding="utf-8")
    (tmp_path / "b.txt").write_text("clean", encoding="utf-8")
    (tmp_path / "c.bin").write_bytes(b"\xff\xfe9.9.9")
    files = ["a.txt", "b.txt", "c.bin"]
    assert find_pinned(tmp_path, "9.9.9", files) == ["a.txt"]
