"""Hypothesis properties of the CloudFormation ingest.

Templates are generated as plain dicts (resource order, key order and the
JSON-vs-YAML spelling are free variables); the properties pin what must not
depend on them.
"""

from __future__ import annotations

import json
import random
import re
from typing import Any

import yaml
from hypothesis import given
from hypothesis import strategies as st

from rule_engine.iac import cloudformation as cfn
from rule_engine.iac.emit import Plan, build_plan
from rule_engine.iac.limits import Limits
from rule_engine.iac.model import IacGraph
from rule_engine.iac.typemap import load_type_map

ROWS = load_type_map("aws")
LIMITS = Limits()
_DRAWN = sorted(n for n, r in ROWS.items() if r.kind == "role" and n.startswith("AWS::"))
_PLUMBING = sorted(n for n, r in ROWS.items() if r.kind == "plumbing" and n.startswith("AWS::"))
_IGNORED = sorted(n for n, r in ROWS.items() if r.kind == "ignore" and n.startswith("AWS::"))
_TYPES = _DRAWN + _PLUMBING + _IGNORED + ["AWS::DynamoDB::Table", "AWS::SNS::Topic"]
_SECRET = "AKIAIOSFODNN7EXAMPLE"


@st.composite
def templates(draw: st.DrawFn) -> dict[str, Any]:
    """A template of 1-8 resources whose properties reference each other."""
    count = draw(st.integers(1, 8))
    ids = [f"R{i}" for i in range(count)]
    resources: dict[str, Any] = {}
    for rid in ids:
        refs = draw(st.lists(st.sampled_from(ids + ["Param", "AWS::Region"]), max_size=3))
        props: dict[str, Any] = {f"P{i}": {"Ref": ref} for i, ref in enumerate(refs)}
        if draw(st.booleans()):
            props["Attr"] = {"Fn::GetAtt": [draw(st.sampled_from(ids)), "Arn"]}
        if draw(st.booleans()):
            props["Text"] = {"Fn::Sub": "x-${" + draw(st.sampled_from(ids)) + "}-${!lit}"}
        resources[rid] = {"Type": draw(st.sampled_from(_TYPES)), "Properties": props}
    return {"Parameters": {"Param": {"Type": "String"}}, "Resources": resources}


def _shuffled(template: dict[str, Any], seed: int) -> dict[str, Any]:
    rng = random.Random(seed)

    def shuffle(obj: Any) -> Any:
        if isinstance(obj, dict):
            items = [(k, shuffle(v)) for k, v in obj.items()]
            rng.shuffle(items)
            return dict(items)
        if isinstance(obj, list):
            return [shuffle(v) for v in obj]
        return obj

    shuffled = shuffle(template)
    assert isinstance(shuffled, dict)
    return shuffled


def _graph(text: str) -> IacGraph:
    resources, notes = cfn.parse_text(text, "t", LIMITS)
    return IacGraph(tuple(resources), tuple(notes))


def _plan(template: dict[str, Any]) -> Plan | None:
    """The plan for a template, or ``None`` when it draws nothing (then there is no Snapshot)."""
    graph = _graph(json.dumps(template))
    if not any(
        r.native_type in ROWS and ROWS[r.native_type].kind == "role" for r in graph.resources
    ):
        return None
    return build_plan(graph, ROWS, "b", "r", "2026-01-01_0000")


def _short_form_yaml(template: dict[str, Any]) -> str:
    """The template as YAML text using ``!Ref`` / ``!GetAtt`` / ``!Sub`` short forms."""
    text = yaml.safe_dump(template, sort_keys=False, default_flow_style=False)
    text = re.sub(r"\n(\s*)(\w+):\n\s+Ref: (\S+)", r"\n\1\2: !Ref \3", text)
    text = re.sub(r"(\w+):\n(\s+)Fn::Sub: (.+)", r"\1: !Sub \3", text)
    return text


@given(templates(), st.integers(0, 2**16))
def test_resource_and_key_order_do_not_change_the_snapshot(
    template: dict[str, Any], seed: int
) -> None:
    a, b = _plan(template), _plan(_shuffled(template, seed))
    assert (a is None) == (b is None)
    if a is not None and b is not None:
        assert a.files == b.files
        assert a.relationships == b.relationships


@given(templates())
def test_json_and_yaml_spellings_give_the_same_snapshot(template: dict[str, Any]) -> None:
    as_json = _graph(json.dumps(template))
    as_yaml = _graph(yaml.safe_dump(template))
    assert as_json == as_yaml


@given(templates())
def test_short_form_tags_equal_their_long_form(template: dict[str, Any]) -> None:
    long_form = _graph(json.dumps(template))
    text = _short_form_yaml(template)
    if '"Ref"' in json.dumps(template):
        assert "!Ref " in text  # the property is not vacuous
    short_form = _graph(text)
    assert long_form == short_form


@given(templates())
def test_normalisation_is_idempotent(template: dict[str, Any]) -> None:
    once = json.dumps(template, sort_keys=True)
    twice = json.dumps(json.loads(once), sort_keys=True)
    assert once == twice
    assert _graph(once) == _graph(twice)
    a, b = _plan(template), _plan(json.loads(once))
    assert (a is None) == (b is None)
    if a is not None and b is not None:
        assert a.files == b.files


@given(templates(), st.integers(0, 2**16))
def test_ids_come_from_logical_ids_not_input_order(template: dict[str, Any], seed: int) -> None:
    plan = _plan(_shuffled(template, seed))
    if plan is None:
        return
    logical = set(template["Resources"])
    for path, text in plan.files.items():
        if path.startswith("resources/"):
            doc = json.loads(text)
            assert doc["id"] in logical and doc["name"] == doc["id"]
            assert path.endswith(f"-{doc['id'].lower()}/resource.json")
    assert [r.address for r in _graph(json.dumps(template)).resources] == sorted(logical)


@given(templates())
def test_every_resource_is_drawn_or_reported_exactly_once(template: dict[str, Any]) -> None:
    plan = _plan(template)
    if plan is None:
        return
    drawn = {json.loads(t)["id"] for p, t in plan.files.items() if p.startswith("resources/")}
    reported = {f["address"] for f in json.loads(plan.files["failures.json"])["failures"]}
    assert drawn.isdisjoint(reported)
    assert drawn | reported == set(template["Resources"])
    assert plan.drawn == len(drawn)
    assert len(plan.not_drawn) == len(reported)


@given(templates())
def test_edges_join_distinct_drawn_resources_once_per_pair(template: dict[str, Any]) -> None:
    plan = _plan(template)
    if plan is None:
        return
    drawn = {json.loads(t)["id"] for p, t in plan.files.items() if p.startswith("resources/")}
    rels = json.loads(plan.relationships)
    pairs = [frozenset((r["source"], r["target"])) for r in rels]
    assert all(r["source"] in drawn and r["target"] in drawn for r in rels)
    assert all(r["source"] != r["target"] for r in rels)
    assert len(pairs) == len(set(pairs))
    assert rels == sorted(rels, key=lambda r: (r["source"], r["target"], r["kind"]))


@given(templates(), st.sampled_from(["Password", "SecretString", "Note", "Description"]))
def test_property_values_never_reach_the_output(template: dict[str, Any], key: str) -> None:
    for body in template["Resources"].values():
        body["Properties"][key] = _SECRET
        body["Properties"]["Tags"] = [{"Key": "DB_PASSWORD", "Value": _SECRET}]
    plan = _plan(template)
    if plan is not None:
        assert _SECRET not in "".join(plan.files.values()) + plan.relationships


@given(templates())
def test_file_count_in_the_manifest_is_exact(template: dict[str, Any]) -> None:
    plan = _plan(template)
    if plan is None:
        return
    manifest = plan.files["00-MANIFEST.md"]
    match = re.search(r"\| file_count \| (\d+) \|", manifest)
    assert match is not None and int(match.group(1)) == len(plan.files)
