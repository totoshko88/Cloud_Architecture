"""Hypothesis properties of the Terraform JSON ingest.

Raw state documents (format 4) are generated with ``count`` / ``for_each``
instances, module paths, dependencies, link attributes and a planted secret; the
properties pin what must not depend on input order and what must never leak.
"""

from __future__ import annotations

import json
import random
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.iac import terraform_json as tf
from rule_engine.iac.emit import Plan, build_plan, classify
from rule_engine.iac.model import IacGraph
from rule_engine.iac.typemap import load_type_map

ROWS = load_type_map("aws")
_TF = sorted(n for n in ROWS if n.startswith("aws_"))
_TYPES = [*_TF, "aws_dynamodb_table", "random_password"]
_SECRET = "Prop-Planted-Secret-Value-8812"
_MODULES = ["", "module.a", "module.a[0]", 'module.b["x"]']


@st.composite
def states(draw: st.DrawFn) -> dict[str, Any]:
    """A state of 1-7 resources, each with 0-3 instances, that depend on each other."""
    count = draw(st.integers(1, 7))
    specs = [
        (draw(st.sampled_from(_MODULES)), draw(st.sampled_from(_TYPES)), f"r{i}")
        for i in range(count)
    ]
    bases = [f"{m + '.' if m else ''}{t}.{n}" for m, t, n in specs]
    resources: list[dict[str, Any]] = []
    for i, (module, rtype, name) in enumerate(specs):
        kind = draw(st.sampled_from(["single", "count", "for_each"]))
        keys: list[Any] = [None]
        if kind == "count":
            keys = list(range(draw(st.integers(0, 3))))
        elif kind == "for_each":
            keys = draw(
                st.lists(st.sampled_from(["a", "b.c", "d e", "z"]), max_size=3, unique=True)
            )
        instances = []
        for key in keys:
            attrs: dict[str, Any] = {
                "id": f"id-{i}-{key}",
                "password": _SECRET,
                "vpc_id": f"id-{draw(st.integers(0, count - 1))}-None",
                "tags": {"team": "t", "api_token": _SECRET},
            }
            inst: dict[str, Any] = {
                "attributes": attrs,
                "sensitive_attributes": [[{"type": "get_attr", "value": "password"}]],
                "dependencies": draw(st.lists(st.sampled_from(bases), max_size=3)),
            }
            if key is not None:
                inst["index_key"] = key
            instances.append(inst)
        res: dict[str, Any] = {"mode": "managed", "type": rtype, "name": name}
        if module:
            res["module"] = module
        res["instances"] = instances
        resources.append(res)
    return {"version": 4, "resources": resources}


def _graph(doc: dict[str, Any]) -> IacGraph:
    resources, notes = tf.graph_from_document(json.loads(json.dumps(doc)))
    return IacGraph(tuple(resources), tuple(notes))


def _plan(doc: dict[str, Any]) -> Plan | None:
    graph = _graph(doc)
    if not any(
        r.native_type in ROWS and ROWS[r.native_type].kind == "role" for r in graph.resources
    ):
        return None
    try:
        return build_plan(graph, ROWS, "b", "r", "2026-01-01_0000", True, "terraform")
    except tf.IngestError as exc:  # two for_each keys that slug alike ("b.c" vs a "b-c")
        assert "collapse to the same node id" in str(exc)
        return None


def _shuffled(doc: dict[str, Any], seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    out = json.loads(json.dumps(doc))
    rng.shuffle(out["resources"])
    for res in out["resources"]:
        rng.shuffle(res["instances"])
        for inst in res["instances"]:
            rng.shuffle(inst["dependencies"])
    return out


@given(states(), st.integers(0, 2**16))
def test_resource_and_instance_order_do_not_change_the_snapshot(
    doc: dict[str, Any], seed: int
) -> None:
    a, b = _plan(doc), _plan(_shuffled(doc, seed))
    assert (a is None) == (b is None)
    if a is not None and b is not None:
        assert (a.files, a.relationships, a.topology) == (b.files, b.relationships, b.topology)


@given(states())
def test_every_instance_is_drawn_or_reported_exactly_once(doc: dict[str, Any]) -> None:
    graph = _graph(doc)
    drawn, skipped = classify(graph, ROWS)
    total = sum(len(r["instances"]) for r in doc["resources"])
    assert len(drawn) + len(skipped) == len(graph.resources) == total
    assert {r.address for r in drawn}.isdisjoint(d.address for d in skipped)


@given(states())
def test_addresses_are_unique_and_carry_the_index(doc: dict[str, Any]) -> None:
    addresses = [r.address for r in _graph(doc).resources]
    assert len(addresses) == len(set(addresses))
    assert addresses == sorted(addresses)
    for res in doc["resources"]:
        for inst in res["instances"]:
            assert any(a.endswith(tf.index_suffix(inst.get("index_key"))) for a in addresses)


@given(states())
def test_planted_secrets_never_reach_the_output(doc: dict[str, Any]) -> None:
    plan = _plan(doc)
    if plan is None:
        return
    blob = "".join(plan.files.values()) + plan.relationships + (plan.topology or "")
    assert _SECRET not in blob


@given(states())
def test_references_only_name_instances_of_the_document(doc: dict[str, Any]) -> None:
    graph = _graph(doc)
    known = {r.address for r in graph.resources}
    for res in graph.resources:
        assert res.address not in res.refs
        assert set(res.refs) <= known
        assert list(res.refs) == sorted(set(res.refs))
