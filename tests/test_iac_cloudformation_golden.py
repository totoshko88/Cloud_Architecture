"""Golden + behaviour tests for the static CloudFormation ingest (``rule-engine-ingest``).

The expected Snapshot of each fixture is stored as one JSON bundle
(``expected/<fixture>.tree.json``: relative path -> text) rather than as a real
``inventory-*`` folder, so the repo-wide gates that scan for Snapshot folders do
not pick the fixtures up. Regenerate after a deliberate change with::

    python tests/test_iac_cloudformation_golden.py --regen
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

import pytest

from rule_engine import cli as lint_cli
from rule_engine import snapshot_gate
from rule_engine.constants import DRAW_ROLES
from rule_engine.draw_cli import generate
from rule_engine.iac import cli as ingest_cli
from rule_engine.iac.typemap import load_type_map
from rule_engine.normalizer import resolve_resource_type

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "iac" / "cloudformation"
EXPECTED = FIXTURES / "expected"
NAMES = (
    "cfn-1-web-tier.yaml",
    "cfn-2-web-tier.json",
    "cfn-3-unmapped.yaml",
    "cfn-4-conditions.yaml",
    "cfn-6-roles.yaml",
    "sam-1-serverless.yaml",
    "sam-2-list-transform.json",
)
REGION = "us-east-1"


def _boundary(name: str) -> str:
    return name.split("-")[0] + name.split("-")[1] + "-test"


def run_ingest(name: str, out: Path, *extra: str) -> int:
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return ingest_cli.main(
            [
                "--from",
                "cloudformation",
                "--input",
                str(FIXTURES / name),
                "--out",
                str(out),
                "--boundary-id",
                _boundary(name),
                "--region",
                REGION,
                *extra,
            ]
        )


def tree(out: Path) -> dict[str, str]:
    return {
        p.relative_to(out).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(out.rglob("*"))
        if p.is_file()
    }


def snapshot_dir(out: Path) -> Path:
    (found,) = sorted(out.glob("inventory-*"))
    return found


@pytest.mark.parametrize("name", NAMES)
def test_ingest_matches_golden_tree(name: str, tmp_path: Path) -> None:
    assert run_ingest(name, tmp_path) == 0
    expected = json.loads((EXPECTED / f"{name}.tree.json").read_text(encoding="utf-8"))
    assert tree(tmp_path) == expected


@pytest.mark.parametrize("name", NAMES)
def test_snapshot_passes_the_snapshot_gate(name: str, tmp_path: Path) -> None:
    run_ingest(name, tmp_path)
    report = snapshot_gate.check_snapshot(snapshot_dir(tmp_path))
    assert report.ok, [str(f) for f in report.findings]
    assert report.warnings == [], [str(f) for f in report.warnings]


@pytest.mark.parametrize("name", NAMES)
def test_draw_produces_a_publishable_diagram(name: str, tmp_path: Path) -> None:
    run_ingest(name, tmp_path)
    rels = json.loads((tmp_path / "relationships.json").read_text(encoding="utf-8"))
    result = generate(
        snapshot_dir(tmp_path), "aws", "landscape", tmp_path / "dia", rels, export=False
    )
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lint_cli.main(["--file", str(result["drawio"]), "--json"])
    data = json.loads(buf.getvalue())
    report = data[0] if isinstance(data, list) else data
    blocking = [f for f in report["findings"] if f["severity"] in ("CRITICAL", "ERROR")]
    assert blocking == [], blocking
    assert report["eligible_for_publication"] is True


def test_not_drawn_resources_are_reported_not_dropped(tmp_path: Path) -> None:
    run_ingest("cfn-3-unmapped.yaml", tmp_path)
    failures = json.loads((snapshot_dir(tmp_path) / "failures.json").read_text(encoding="utf-8"))
    reasons = {f["address"]: f["reason"] for f in failures["failures"]}
    assert reasons == {
        "Api": "unmapped",
        "Events": "unmapped",
        "HandlerLogs": "ignored",
        "HandlerRole": "ignored",
        "Topic": "unmapped",
    }


def test_unmapped_types_are_never_drawn(tmp_path: Path) -> None:
    run_ingest("cfn-3-unmapped.yaml", tmp_path)
    text = "".join(
        p.read_text(encoding="utf-8")
        for p in snapshot_dir(tmp_path).glob("*.json")
        if p.name != "failures.json"
    )
    for native in ("Kinesis", "EventBus", "AppSync"):
        assert native not in text


def test_strict_types_exits_2_only_when_something_is_unmapped(tmp_path: Path) -> None:
    assert run_ingest("cfn-3-unmapped.yaml", tmp_path / "a", "--strict-types") == 2
    assert run_ingest("cfn-1-web-tier.yaml", tmp_path / "b", "--strict-types") == 0


def test_ingest_prints_an_unmapped_summary_on_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ingest_cli.main(
        [
            "--from",
            "cloudformation",
            "--input",
            str(FIXTURES / "cfn-3-unmapped.yaml"),
            "--out",
            str(tmp_path),
        ]
    )
    err = capsys.readouterr().err
    assert "unmapped: Events (AWS::Kinesis::Stream)" in err
    assert "3 drawn, 5 not drawn" in err


def test_edges_follow_the_documented_directions(tmp_path: Path) -> None:
    run_ingest("cfn-1-web-tier.yaml", tmp_path)
    rels = json.loads((tmp_path / "relationships.json").read_text(encoding="utf-8"))
    pairs = {(r["source"], r["target"], r["kind"]) for r in rels}
    assert pairs == {
        ("Distribution", "LoadBalancer", "reference"),
        ("LoadBalancer", "WebServers", "via-plumbing"),
        ("JobQueue", "Worker", "via-plumbing"),
        ("Worker", "AssetsBucket", "reference"),
        ("Worker", "Database", "reference"),
    }
    assert all(r["label"] and not r["label"].isdigit() for r in rels)


def test_json_and_yaml_forms_agree_on_the_shared_resources(tmp_path: Path) -> None:
    run_ingest("cfn-1-web-tier.yaml", tmp_path / "y")
    run_ingest("cfn-2-web-tier.json", tmp_path / "j")
    y = json.loads((tmp_path / "y" / "relationships.json").read_text(encoding="utf-8"))
    j = json.loads((tmp_path / "j" / "relationships.json").read_text(encoding="utf-8"))
    ykeys = {(r["source"], r["target"]) for r in y}
    jkeys = {(r["source"], r["target"]) for r in j}
    assert jkeys <= ykeys
    assert ("LoadBalancer", "WebServers") in jkeys


def test_notes_for_conditions_nested_stacks_tags_and_references(tmp_path: Path) -> None:
    run_ingest("cfn-4-conditions.yaml", tmp_path)
    failures = json.loads((snapshot_dir(tmp_path) / "failures.json").read_text(encoding="utf-8"))
    notes = {(n["address"], n["reason"], n["detail"]) for n in failures["notes"]}
    assert ("Replica", "conditional", "has a Condition: may not exist") in notes
    assert ("App", "unresolved-reference", "NoSuchResource") in notes
    assert ("", "unknown-tag", "!Frobnicate") in notes
    assert any(r == "transform-not-expanded" for _, r, _ in notes)
    assert not any(d in ("NotAReference", "Env", "AWS::Region") for _, _, d in notes)
    reasons = {f["address"]: f["reason"] for f in failures["failures"]}
    assert reasons == {"Child": "opaque-nested-stack"}
    rels = json.loads((tmp_path / "relationships.json").read_text(encoding="utf-8"))
    assert [(r["source"], r["target"]) for r in rels] == [("App", "Primary")]


def test_no_template_value_reaches_the_snapshot(tmp_path: Path) -> None:
    run_ingest("cfn-1-web-tier.yaml", tmp_path)
    blob = "".join(tree(tmp_path).values())
    assert "Zq8vK2mP9xLw4Tn7RbY1" not in blob  # NoEcho parameter default
    assert "10.0.0.0/16" not in blob and "postgres" not in blob  # property values
    assert '"team": "platform"' in blob  # literal tags are the one copied attribute


def test_folder_stamp_is_a_constant_unless_overridden(tmp_path: Path) -> None:
    run_ingest("cfn-1-web-tier.yaml", tmp_path / "a")
    run_ingest("cfn-1-web-tier.yaml", tmp_path / "b", "--stamp", "2027-03-04_0530")
    assert snapshot_dir(tmp_path / "a").name.endswith("-2026-01-01_0000")
    assert snapshot_dir(tmp_path / "b").name.endswith("-2027-03-04_0530")


def test_every_role_row_is_a_known_role_and_agrees_with_the_terminology() -> None:
    rows = load_type_map("aws")
    assert len(rows) >= 60
    for native, row in rows.items():
        if row.kind != "role":
            continue
        assert row.role in DRAW_ROLES, native
        resolved = resolve_resource_type(native, "aws")
        assert resolved in (None, row.role), (native, resolved, row.role)


def test_rule_engine_ingest_is_a_registered_console_script() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'rule-engine-ingest = "rule_engine.iac.cli:main"' in text


def _regen() -> None:  # pragma: no cover - maintenance helper
    import tempfile

    for name in NAMES:
        with tempfile.TemporaryDirectory() as tmp:
            run_ingest(name, Path(tmp))
            EXPECTED.mkdir(exist_ok=True)
            payload = json.dumps(tree(Path(tmp)), indent=2, sort_keys=True) + "\n"
            (EXPECTED / f"{name}.tree.json").write_text(payload, encoding="utf-8")


if __name__ == "__main__":  # pragma: no cover
    if "--regen" in sys.argv:
        _regen()
