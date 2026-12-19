"""Callout and facts lint (1.24.0 PR B3): callout-duplicates-flow, callout-anchor-distance,
fact-unsourced, the companion ``facts:`` block and the ``rule-engine-draw --facts`` writer.

Fixtures under ``tests/fixtures/semantics`` use built-in aws4 stencils: no icon pack is needed.
"""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import pytest
import yaml

from rule_engine import draw_cli
from rule_engine.callout_facts import (
    Fact,
    box_gap,
    duplicates_flow,
    parse_facts_block,
    unsourced_claims,
)
from rule_engine.cli import parse_artifacts
from rule_engine.diagram_layout import Callout, callout_cell
from rule_engine.linter import lint

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "semantics"
RULES = ("callout-duplicates-flow", "callout-anchor-distance", "fact-unsourced")
CASES = (
    ("callout-dup", "callout-duplicates-flow"),
    ("callout-anchor", "callout-anchor-distance"),
    ("fact", "fact-unsourced"),
)


def _found(path: Path) -> dict[str, dict]:
    art = parse_artifacts(str(path))[0]
    return {f["rule"]: f for f in lint(art)["findings"] if f["rule"] in RULES}


@pytest.mark.parametrize(("stem", "rule"), CASES)
def test_fail_fixture_trips_only_its_rule_as_warning(stem, rule):
    found = _found(FIXTURES / f"{stem}-fail.drawio")
    assert list(found) == [rule]
    assert found[rule]["severity"] == "WARNING"


@pytest.mark.parametrize(("stem", "rule"), CASES)
def test_pass_fixture_is_clean(stem, rule):
    assert _found(FIXTURES / f"{stem}-pass.drawio") == {}


@pytest.mark.parametrize(("stem", "rule"), CASES[:2])
@pytest.mark.parametrize(
    ("cls", "expect"), [("flow", False), ("landscape", False), ("topology", True), ("slide", True)]
)
def test_flow_and_anchor_rules_are_gated_to_slide_and_topology(tmp_path, stem, rule, cls, expect):
    shutil.copy(FIXTURES / f"{stem}-fail.drawio", tmp_path / "x.drawio")
    (tmp_path / "x.diagram.md").write_text(f"---\ndiagram_class: {cls}\n---\n# x\n")
    assert (rule in _found(tmp_path / "x.drawio")) is expect


def test_fact_rule_applies_to_every_class(tmp_path):
    shutil.copy(FIXTURES / "fact-fail.drawio", tmp_path / "x.drawio")
    (tmp_path / "x.diagram.md").write_text("---\ndiagram_class: flow\n---\n# x\n")
    assert "fact-unsourced" in _found(tmp_path / "x.drawio")


def test_reasons_name_the_callout_and_the_cause():
    assert _found(FIXTURES / "callout-dup-fail.drawio")["callout-duplicates-flow"]["reason"] == (
        "callout-1:step-1"
    )
    reason = _found(FIXTURES / "callout-anchor-fail.drawio")["callout-anchor-distance"]["reason"]
    assert reason.startswith("callout-1:anchor-a:")
    assert _found(FIXTURES / "fact-fail.drawio")["fact-unsourced"]["reason"] == (
        "callout-1:under 60 s;callout-1:since march 2024"
    )


def test_a_callout_without_anchor_is_not_measured(tmp_path):
    text = (FIXTURES / "callout-anchor-fail.drawio").read_text().replace(";kiroAnchor=a", "")
    (tmp_path / "x.drawio").write_text(text)
    shutil.copy(FIXTURES / "callout-anchor-fail.diagram.md", tmp_path / "x.diagram.md")
    assert _found(tmp_path / "x.drawio") == {}


def test_a_fact_with_no_source_does_not_back_the_claim(tmp_path):
    shutil.copy(FIXTURES / "fact-pass.drawio", tmp_path / "x.drawio")
    md = (FIXTURES / "fact-pass.diagram.md").read_text()
    (tmp_path / "x.diagram.md").write_text(md.replace("https://docs.example.com/failover", "n/a"))
    assert list(_found(tmp_path / "x.drawio")) == ["fact-unsourced"]


# ------------------------------------------------------------------ pure parts


@pytest.mark.parametrize(
    ("callout", "flow", "dup"),
    [
        ("a calls b to store the order", ["Flow", "1. a calls b to store the order"], True),
        ("Orders queued", ["Flow", "3. Orders are queued"], False),  # two tokens: not compared
        ("The order is queued for billing", ["2. Order queued for billing"], True),
        ("Retries use backoff on errors", ["1. a calls b to store the order"], False),
        ("", ["1. a calls b to store the order"], False),
    ],
)
def test_duplicates_flow_table(callout, flow, dup):
    assert bool(duplicates_flow(callout, flow)) is dup


def test_duplicates_flow_compares_each_callout_line():
    text = "Note\nPayments are charged after the order ships"
    assert duplicates_flow(text, ["4. Payments charged after order ships"]) == [0]


@pytest.mark.parametrize(
    ("text", "claims"),
    [
        ("Since March 2024 the queue is regional", ["since march 2024"]),
        ("Under 99.9% availability", ["under 99.9%"]),
        ("Typically 5 s end to end", ["typically 5 s"]),
        ("up to 300 ms and > 20 min", ["up to 300 ms", "> 20 min"]),
        ("Launched 2023, revised 2025", ["2023", "2025"]),
        ("3 AZs, CIDR 10.20.0.0/16, port 2049, 2024.5, v2024x", []),
        ("About 5 seconds", []),
    ],
)
def test_claims_table(text, claims):
    assert unsourced_claims(text, ()) == claims


def test_a_fact_backs_a_claim_only_by_containing_it():
    facts = (Fact("Failover is under 60 s", "https://x.test/a", "2026-10-01"),)
    assert unsourced_claims("Failover: under  60 S", facts) == []
    assert unsourced_claims("Failover: under 90 s", facts) == ["under 90 s"]


def test_box_gap():
    assert box_gap((0, 0, 10, 10), (5, 5, 10, 10)) == 0.0
    assert box_gap((0, 0, 10, 10), (13, 14, 10, 10)) == 5.0
    assert box_gap((0, 0, 10, 10), (30, 0, 10, 10)) == 20.0


def test_parse_facts_block():
    ok = {"text": " Up  to 5 s ", "source": "https://x.test/a", "as_of": date(2026, 10, 1)}
    assert parse_facts_block({"facts": [ok]}) == (
        (Fact("Up to 5 s", "https://x.test/a", "2026-10-01"),),
        (),
    )
    assert parse_facts_block(None) == ((), ())
    assert parse_facts_block({}) == ((), ())
    assert parse_facts_block({"facts": "x"}) == ((), ("facts-not-a-list",))
    bad = [
        {"text": "t", "source": "ftp://x", "as_of": "2026-10-01"},
        {"text": "", "source": "https://x.test", "as_of": "10/1/2026"},
        "row",
    ]
    assert parse_facts_block({"facts": bad}) == (
        (),
        ("fact-1:bad-source", "fact-2:bad-text+as_of", "fact-3:not-a-mapping"),
    )


# ------------------------------------------------------------------ builder and writer


def test_callout_anchor_token_is_written_only_when_set():
    plain = callout_cell(Callout("c", "t", 0, 0))
    assert "kiroAnchor" not in plain
    assert ";kiroAnchor=n1" in callout_cell(Callout("c", "t", 0, 0, anchor="n1"))


def test_placed_callouts_carry_their_anchor():
    from rule_engine.layout import layout
    from rule_engine.layout.callouts import placed_callouts
    from tests.test_fde_layout_1_21_0 import _callout_spec

    placed = layout(_callout_spec([("n1", "x", "b0")]), strict=False)
    assert [c.anchor for c in placed_callouts(placed)] == ["b0"]


FACTS = (Fact("Failover is under 60 s", "https://x.test/a?b=1", "2026-10-01"),)


def test_companion_without_facts_is_unchanged():
    base = draw_cli.build_companion("aws", "simple", "x")
    assert draw_cli.build_companion("aws", "simple", "x", facts=()) == base
    assert "facts:" not in base


def test_companion_facts_block_round_trips_through_the_parser():
    from rule_engine import kb_validator

    text = draw_cli.build_companion("aws", "simple", "x", facts=FACTS)
    block, _body = kb_validator.split_frontmatter(text)
    assert parse_facts_block(yaml.safe_load(block)) == (FACTS, ())
    tricky = (Fact('He said "under 5 s": ok', "https://x.test/a", "2026-10-01"),)
    block, _ = kb_validator.split_frontmatter(
        draw_cli.build_companion("aws", "simple", "x", facts=tricky)
    )
    assert parse_facts_block(yaml.safe_load(block)) == (tricky, ())


def test_load_facts_reads_json_and_rejects_bad_rows(tmp_path):
    good = tmp_path / "f.json"
    good.write_text(
        json.dumps([{"text": "t", "source": "https://x.test", "as_of": "2026-10-01"}]),
        encoding="utf-8",
    )
    assert draw_cli._load_facts(good) == (Fact("t", "https://x.test", "2026-10-01"),)
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps([{"text": "t"}]), encoding="utf-8")
    with pytest.raises(draw_cli.DrawError, match="fact-1:bad-source\\+as_of"):
        draw_cli._load_facts(bad)
    with pytest.raises(draw_cli.DrawError, match="cannot read"):
        draw_cli._load_facts(tmp_path / "missing.json")


def test_facts_section_lists_each_fact():
    assert draw_cli.facts_markdown(FACTS) == (
        "## Facts\n\n- Failover is under 60 s ([source](https://x.test/a?b=1), as of 2026-10-01)"
    )
