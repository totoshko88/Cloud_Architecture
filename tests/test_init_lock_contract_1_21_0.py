"""1.21.0 (item 18): only ``rule-engine-init`` (without ``--check``) writes the lock.

``.kiro/rule-engine-init.lock.json`` showed up in workspaces whose agents only
ran gates. Pin the contract: no gate CLI and no ``--check`` creates it.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCK = Path(".kiro") / "rule-engine-init.lock.json"
_EX = ROOT / "examples" / "generic"


def _run(code: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, timeout=300
    )


def _call(module: str, argv: list[str]) -> str:
    return f"import sys; from rule_engine.{module} import main; sys.exit(main({argv!r}))"


def _tree(root: Path) -> dict[str, tuple[int, int]]:
    return {
        str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture()
def ws(tmp_path: Path) -> Path:
    src = sorted(_EX.glob("01-*.drawio"))[0]
    for ext in (".drawio", ".diagram.md", ".drawio.png"):
        f = src.with_name(src.name[: -len(".drawio")] + ext)
        if f.exists():
            shutil.copy(f, tmp_path / f.name)
    shutil.copytree(ROOT / "schemas", tmp_path / "schemas")
    snap = next(_EX.glob("inventory-generic-*"))
    shutil.copytree(snap, tmp_path / snap.name)
    return tmp_path


def _drawio(ws: Path) -> str:
    return next(ws.glob("*.drawio")).name


def test_gate_clis_that_only_read_leave_the_tree_untouched(ws: Path):
    d = _drawio(ws)
    calls = {
        "lint": ["--file", d],
        "raster_gate": ["--file", d],
        "validate_schema_cli": ["--schema", "schemas/inventory.schema.json", "--targets", "nothing/*.json"],
        "reconcile": ["--provider", "generic", "--snapshot", next(ws.glob("inventory-generic-*")).name, "--diagram", d],
    }
    before = _tree(ws)
    for module, argv in calls.items():
        proc = _run(_call(module if module != "lint" else "cli", argv), ws)
        assert proc.returncode in (0, 1), (module, proc.stderr[-400:])
        assert not (ws / LOCK).exists(), module
    assert _tree(ws) == before


def test_export_raster_never_writes_the_lock(ws: Path):
    # It may write the PNG (or fail without draw.io); the lock is never its output.
    _run(_call("export_raster", ["--file", _drawio(ws)]), ws)
    assert not (ws / LOCK).exists()


def test_init_check_does_not_write_and_init_does(ws: Path):
    check = _run(_call("init_workspace", ["--check", str(ws)]), ws)
    assert check.returncode in (0, 1), check.stderr[-400:]
    assert not (ws / LOCK).exists()
    init = _run(_call("init_workspace", [str(ws)]), ws)
    assert init.returncode == 0, init.stderr[-400:]
    assert (ws / LOCK).is_file()


def test_only_init_workspace_references_the_lock_file():
    offenders = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "src" / "rule_engine").rglob("*.py")
        if p.name != "init_workspace.py"
        and "rule-engine-init.lock" in p.read_text(encoding="utf-8")
    ]
    assert offenders == []
