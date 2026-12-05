"""``rule-engine-lint --format sarif``: structure, mapping, determinism, golden.

The official SARIF 2.1.0 schema is not vendored (OASIS publishes it without an
MIT-compatible licence), so ``test_sarif_structure`` checks the required SARIF
properties by hand instead of validating against the schema.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import rule_engine
from rule_engine.cli import main
from rule_engine.linter import RULE_SPECS
from rule_engine.sarif import build_sarif, dumps, relative_uri, sarif_level

ROOT = Path(__file__).resolve().parent.parent
RULESET = (ROOT / ".kiro" / "steering" / "diagram-lint.md").read_text(encoding="utf-8")
EXAMPLE = "examples/generic/01-generic-reference-architecture.drawio"
GOLDEN = ROOT / "tests" / "fixtures" / "lint_sarif_generic_01.sarif"


def _run(capsys, monkeypatch, *args: str) -> str:
    monkeypatch.chdir(ROOT)
    main([*args, "--today", "2026-12-02", "--workspace-root", str(ROOT)])
    return capsys.readouterr().out


def _rec(file: str, *findings: dict, label: str | None = None) -> dict:
    return {"file": file, "label": label or file, "findings": list(findings)}


def _f(rule: str, severity: str, offenders=(), reason: str = "r") -> dict:
    return {"rule": rule, "severity": severity, "offenders": list(offenders), "reason": reason}


VERSION_PLACEHOLDER = "<engine-version>"


def _with_placeholder_version(out: str) -> str:
    """Swap the engine version for a stable placeholder, keeping the bytes otherwise."""
    log = json.loads(out)
    log["runs"][0]["tool"]["driver"]["version"] = VERSION_PLACEHOLDER
    return dumps(log) + ("\n" if out.endswith("\n") else "")


def test_format_sarif_matches_golden(capsys, monkeypatch):
    out = _run(capsys, monkeypatch, "--file", EXAMPLE, "--format", "sarif")
    assert json.loads(out)["runs"][0]["tool"]["driver"]["version"] == rule_engine.__version__
    assert _with_placeholder_version(out) == GOLDEN.read_text(encoding="utf-8")


def test_sarif_golden_pins_no_engine_version():
    assert rule_engine.__version__ not in GOLDEN.read_text(encoding="utf-8")


def test_sarif_structure(capsys, monkeypatch):
    log = json.loads(_run(capsys, monkeypatch, "--all", "--format", "sarif"))
    assert log["version"] == "2.1.0"
    assert log["$schema"].endswith("sarif-2.1.0.json")
    (run,) = log["runs"]
    driver = run["tool"]["driver"]
    assert driver["name"] == "rule-engine-lint"
    assert driver["version"] == rule_engine.__version__
    ids = [r["id"] for r in driver["rules"]]
    assert ids == sorted(ids)
    assert set(RULE_SPECS) <= set(ids)
    for rule in driver["rules"]:
        assert rule["shortDescription"]["text"]
        assert rule["defaultConfiguration"]["level"] in {"error", "warning", "note"}
    assert run["results"]
    for res in run["results"]:
        assert driver["rules"][res["ruleIndex"]]["id"] == res["ruleId"]
        assert res["level"] in {"error", "warning", "note"}
        assert res["message"]["text"]
        uri = res["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        assert not uri.startswith("/") and ":" not in uri and "\\" not in uri


def test_sarif_has_no_host_or_time_data(capsys, monkeypatch):
    out = _run(capsys, monkeypatch, "--all", "--format", "sarif")
    assert str(ROOT) not in out
    assert "2026-12-02" not in out


def test_sarif_output_is_repeatable(capsys, monkeypatch):
    a = _run(capsys, monkeypatch, "--all", "--format", "sarif")
    b = _run(capsys, monkeypatch, "--all", "--format", "sarif")
    assert a == b


def test_json_output_unchanged_by_sarif_option(capsys, monkeypatch):
    out = _run(capsys, monkeypatch, "--file", EXAMPLE, "--format", "json")
    assert out == (ROOT / "tests" / "fixtures" / "lint_json_generic_01.json").read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize(
    ("severity", "level"),
    [
        ("CRITICAL", "error"),
        ("ERROR", "error"),
        ("WARNING", "warning"),
        ("INFO", "note"),
        ("info", "note"),
        ("bogus", "warning"),
    ],
)
def test_severity_mapping(severity, level):
    assert sarif_level(severity) == level


def test_default_level_follows_rule_severity():
    log = build_sarif([], RULESET, str(ROOT))
    levels = {
        r["id"]: r["defaultConfiguration"]["level"]
        for r in log["runs"][0]["tool"]["driver"]["rules"]
    }
    assert levels["frontmatter"] == "error"
    assert levels["edge-label"] == "warning"


def test_empty_result():
    log = build_sarif([_rec("a.drawio")], RULESET, str(ROOT))
    assert log["runs"][0]["results"] == []
    assert log["runs"][0]["tool"]["driver"]["rules"]


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("examples/a/b.drawio", "examples/a/b.drawio"),
        ("./examples/a/b.drawio", "examples/a/b.drawio"),
        ("examples\\a\\b.drawio", "examples/a/b.drawio"),
        (str(ROOT / "examples" / "x.drawio"), "examples/x.drawio"),
        ("C:\\Users\\me\\x.drawio", "x.drawio"),
        ("/elsewhere/y.drawio", "y.drawio"),
        ("../up/z.drawio", "z.drawio"),
    ],
)
def test_relative_uri(path, expected):
    assert relative_uri(path, str(ROOT)) == expected


def test_escaping_round_trips():
    nasty = 'q"uote \\ back <tag> \u00e9 \n newline'
    rec = _rec("a.drawio", _f("edge-label", "WARNING", ['id"1'], nasty))
    text = dumps(build_sarif([rec], RULESET, str(ROOT)))
    res = json.loads(text)["runs"][0]["results"][0]
    assert res["message"]["text"] == nasty
    assert res["locations"][0]["logicalLocations"][0]["name"] == 'id"1'


def test_line_offenders_become_region_not_logical_location():
    rec = _rec("s.json", _f("secret-safety", "CRITICAL", ["line:7"], "secret"))
    loc = build_sarif([rec], RULESET, str(ROOT))["runs"][0]["results"][0]["locations"][0]
    assert loc["physicalLocation"]["region"] == {"startLine": 7}
    assert "logicalLocations" not in loc


def test_page_label_is_kept_as_property():
    rec = _rec("m.drawio", _f("edge-label", "WARNING", ["e1"]), label="m.drawio#Page-2")
    res = build_sarif([rec], RULESET, str(ROOT))["runs"][0]["results"][0]
    assert res["properties"] == {"page": "Page-2"}


def test_ordering_independence():
    recs = [
        _rec("b.drawio", _f("edge-label", "WARNING", ["e2"]), _f("node-count", "ERROR", ["n1"])),
        _rec("a.drawio", _f("legend-present", "ERROR"), _f("edge-label", "WARNING", ["e1"])),
    ]
    forward = dumps(build_sarif(recs, RULESET, str(ROOT)))
    shuffled = [
        {**recs[0], "findings": list(reversed(recs[0]["findings"]))},
        {**recs[1], "findings": list(reversed(recs[1]["findings"]))},
    ]
    backward = dumps(build_sarif(list(reversed(shuffled)), RULESET, str(ROOT)))
    assert forward == backward
    uris = [
        r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        for r in json.loads(forward)["runs"][0]["results"]
    ]
    assert uris == sorted(uris)


def test_unknown_rule_is_listed():
    rec = _rec("a.drawio", _f("zz-future-rule", "WARNING"))
    run = build_sarif([rec], RULESET, str(ROOT))["runs"][0]
    assert "zz-future-rule" in [r["id"] for r in run["tool"]["driver"]["rules"]]
