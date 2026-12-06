"""``line-contrast`` is an ERROR (1.18.0): it fails the default gate."""

from __future__ import annotations

import shutil
from pathlib import Path

from rule_engine.cli import main
from rule_engine.linter import RULES, Severity

ROOT = Path(__file__).resolve().parent.parent
STEM = "examples/generic/01-generic-reference-architecture"


def _copy(tmp_path: Path, *, stroke: str, background: str | None) -> str:
    (tmp_path / "examples" / "generic").mkdir(parents=True)
    for ext in (".diagram.md", ".drawio.png"):
        shutil.copy(ROOT / (STEM + ext), tmp_path / (STEM + ext))
    text = (ROOT / (STEM + ".drawio")).read_text(encoding="utf-8")
    text = text.replace(
        "edgeStyle=orthogonalEdgeStyle;", f"edgeStyle=orthogonalEdgeStyle;strokeColor={stroke};"
    )
    if background:
        text = text.replace("<mxGraphModel ", f'<mxGraphModel background="{background}" ', 1)
    target = tmp_path / (STEM + ".drawio")
    target.write_text(text, encoding="utf-8")
    return str(target)


def _exit(tmp_path: Path, path: str, *extra: str) -> int:
    return main(
        ["--file", path, "--workspace-root", str(tmp_path), "--today", "2026-12-02", *extra]
    )


def test_rule_severities():
    sev = {spec.name: spec.default for spec, _ in RULES}
    assert sev["line-contrast"] is Severity.ERROR
    assert sev["text-contrast"] is Severity.WARNING


def test_low_contrast_edge_fails_the_default_gate(tmp_path):
    path = _copy(tmp_path, stroke="#EEEEEE", background=None)
    assert _exit(tmp_path, path) == 1


def test_no_fail_on_value_relaxes_an_error(tmp_path):
    # an ERROR makes the artifact ineligible for publication whatever --fail-on says
    path = _copy(tmp_path, stroke="#EEEEEE", background=None)
    assert _exit(tmp_path, path, "--fail-on", "critical") == 1


def test_light_edges_on_a_dark_page_pass(tmp_path):
    path = _copy(tmp_path, stroke="#EEEEEE", background="#1E1E1E")
    assert _exit(tmp_path, path) == 0
