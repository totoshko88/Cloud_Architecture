"""``rule-engine-draw --type landscape`` writes the paired summary beside the landscape."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

from rule_engine import cli as lint_cli
from rule_engine.draw_cli import generate, main
from rule_engine.iac import cli as ingest_cli

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "tests" / "fixtures" / "iac" / "cloudformation" / "cfn-1-web-tier.yaml"


def _ingest(out: Path) -> tuple[Path, list]:
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        code = ingest_cli.main(
            ["--from", "cloudformation", "--input", str(TEMPLATE), "--out", str(out)]
        )
    assert code == 0
    snap = sorted(out.glob("inventory-*"))[0]
    return snap, json.loads((out / "relationships.json").read_text(encoding="utf-8"))


def _lint(path: Path) -> list[dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lint_cli.main(["--file", str(path), "--json"])
    data = json.loads(buf.getvalue())
    report = data[0] if isinstance(data, list) else data
    return report["findings"]


def test_landscape_writes_a_resolving_summary(tmp_path: Path) -> None:
    snap, rels = _ingest(tmp_path)
    res = generate(snap, "aws", "landscape", tmp_path / "dia", rels, export=False)
    summary = Path(res["summary"]["drawio"])
    assert summary.name == "dia-summary.drawio"
    companion = Path(res["summary"]["companion"]).read_text(encoding="utf-8")
    assert "diagram_class: flow" in companion
    assert "detailed_view: dia" in companion
    for path in (Path(res["drawio"]), summary):
        rules = {f["rule"]: f["severity"] for f in _lint(path)}
        assert "summary-of-unresolved" not in rules
    assert not [f for f in _lint(summary) if f["severity"] in ("ERROR", "CRITICAL")]


def test_summary_is_opt_out_and_flow_types_unchanged(tmp_path: Path) -> None:
    snap, rels = _ingest(tmp_path)
    res = generate(snap, "aws", "landscape", tmp_path / "a", rels, export=False, summary=False)
    assert res["summary"] is None
    assert not (tmp_path / "a-summary.drawio").exists()
    flow = generate(snap, "aws", "summary", tmp_path / "b", rels, export=False)
    assert flow["summary"] is None
    assert sorted(p.name for p in tmp_path.glob("b*")) == ["b.diagram.md", "b.drawio"]


def test_landscape_files_do_not_depend_on_the_summary(tmp_path: Path) -> None:
    snap, rels = _ingest(tmp_path)
    generate(snap, "aws", "landscape", tmp_path / "x" / "dia", rels, export=False)
    generate(snap, "aws", "landscape", tmp_path / "y" / "dia", rels, export=False, summary=False)
    for ext in (".drawio", ".diagram.md"):
        assert (tmp_path / "x" / f"dia{ext}").read_bytes() == (
            tmp_path / "y" / f"dia{ext}"
        ).read_bytes()


def test_cli_no_summary_flag(tmp_path: Path) -> None:
    snap, rels = _ingest(tmp_path)
    args = ["--snapshot", str(snap), "--provider", "aws", "--type", "landscape", "--no-export"]
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        assert main([*args, "--out", str(tmp_path / "p" / "dia"), "--no-summary"]) == 0
        assert main([*args, "--out", str(tmp_path / "q" / "dia")]) == 0
    assert not (tmp_path / "p" / "dia-summary.drawio").exists()
    assert (tmp_path / "q" / "dia-summary.drawio").exists()
