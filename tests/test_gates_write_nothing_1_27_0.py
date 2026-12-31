"""Gate CLIs leave the workspace as they found it (consolidated feedback item 18).

The owner saw a ``.kiro/rule-engine-init.lock.json`` appear in a repository
during gate runs. Only ``rule-engine-init`` writes that lock, and the gates are
read-only checks; this pins it. Each gate runs in-process against a copy of the
generic example and the workspace file tree is compared (paths and bytes)
before and after. No icon assets are read.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_LOCK = ".kiro/rule-engine-init.lock.json"
_DRAWIO = "examples/generic/01-generic-reference-architecture.drawio"
_SNAPSHOT = "examples/generic/inventory-generic-env-prod-region-1-2026-09-22_1430"

#: (gate, argument template); ``{ws}`` is the workspace copy.
_GATES = {
    "lint-file": ("cli", ["--file", "{ws}/" + _DRAWIO, "--workspace-root", "{ws}"]),
    "lint-all": ("cli", ["--all", "--workspace-root", "{ws}"]),
    "check-rasters": ("raster_gate", ["--workspace-root", "{ws}"]),
    "check-snapshot": ("snapshot_gate", ["--root", "{ws}"]),
    "check-asset-paths": ("asset_paths_guard", ["--workspace-root", "{ws}"]),
    "verify-icon": ("verify_icon", ["--file", "{ws}/" + _DRAWIO, "--workspace-root", "{ws}"]),
    "validate-schema": ("validate_schema_cli", ["--workspace-root", "{ws}"]),
    "reconcile": (
        "reconcile",
        [
            "--provider",
            "generic",
            "--snapshot",
            "{ws}/" + _SNAPSHOT,
            "--diagram",
            "{ws}/" + _DRAWIO,
        ],
    ),
}


def _workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    shutil.copytree(ROOT / "examples" / "generic", ws / "examples" / "generic")
    shutil.copytree(ROOT / "schemas", ws / "schemas")
    (ws / ".kiro" / "steering").mkdir(parents=True)
    for f in (ROOT / ".kiro" / "steering").glob("diagram-lint*.md"):
        shutil.copy(f, ws / ".kiro" / "steering" / f.name)
    return ws


def _tree(ws: Path) -> dict[str, str]:
    return {
        str(p.relative_to(ws)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(ws.rglob("*"))
        if p.is_file()
    }


@pytest.mark.parametrize("gate", sorted(_GATES))
def test_a_gate_writes_no_file(gate: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    module, template = _GATES[gate]
    ws = _workspace(tmp_path)
    monkeypatch.chdir(ws)
    argv = [a.format(ws=ws) for a in template]
    before = _tree(ws)
    try:
        importlib.import_module(f"rule_engine.{module}").main(argv)
    except SystemExit:
        pass  # only side effects matter, not the verdict
    after = _tree(ws)
    assert after == before
    assert _LOCK not in after
