"""``rule-engine-lint --format json``: schema, determinism, golden output."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from rule_engine.cli import main

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schemas" / "lint-output.schema.json").read_text(encoding="utf-8"))
EXAMPLE = "examples/generic/01-generic-reference-architecture.drawio"
GOLDEN = ROOT / "tests" / "fixtures" / "lint_json_generic_01.json"


def _run(capsys, monkeypatch, *args: str) -> str:
    monkeypatch.chdir(ROOT)
    main([*args, "--today", "2026-12-02", "--workspace-root", str(ROOT)])
    return capsys.readouterr().out


def test_format_json_matches_golden(capsys, monkeypatch):
    out = _run(capsys, monkeypatch, "--file", EXAMPLE, "--format", "json")
    assert out == GOLDEN.read_text(encoding="utf-8")


def test_format_json_validates_against_schema(capsys, monkeypatch):
    payload = json.loads(_run(capsys, monkeypatch, "--file", EXAMPLE, "--format", "json"))
    jsonschema.validate(payload, SCHEMA)


def test_json_flag_is_equivalent_to_format_json(capsys, monkeypatch):
    a = _run(capsys, monkeypatch, "--file", EXAMPLE, "--json")
    b = _run(capsys, monkeypatch, "--file", EXAMPLE, "--format", "json")
    assert a == b


def test_default_format_is_text(capsys, monkeypatch):
    out = _run(capsys, monkeypatch, "--file", EXAMPLE)
    with pytest.raises(json.JSONDecodeError):
        json.loads(out)
    assert EXAMPLE in out


def test_findings_are_sorted(capsys, monkeypatch):
    payload = json.loads(
        _run(
            capsys,
            monkeypatch,
            "--file",
            "examples/aws/02-aws-ha-multiregion-landscape.drawio",
            "--format",
            "json",
        )
    )
    for rec in payload:
        keys = [(f["rule"], f["severity"], f["offenders"], f["reason"]) for f in rec["findings"]]
        assert keys == sorted(keys)
