"""Hypothesis properties of the ARM JSON (Bicep) ingest.

Classic templates with literal names, ``dependsOn`` ``resourceId`` calls and a
planted secret are generated; the properties pin what must not depend on the
order of the resources and what must never leak.
"""

from __future__ import annotations

import json
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.iac import bicep_arm
from rule_engine.iac.emit import build_plan
from rule_engine.iac.limits import Limits
from rule_engine.iac.typemap import load_type_map

ROWS = load_type_map("azure")
_TYPES = sorted(t for t in ROWS if ":" not in t and "/" in t and t.count("/") == 1)
_SECRET = "Prop-Planted-Secret-Value-4471"


@st.composite
def templates(draw: st.DrawFn) -> dict[str, Any]:
    """1-7 resources with unique literal names that depend on each other."""
    count = draw(st.integers(1, 7))
    kinds = [draw(st.sampled_from(_TYPES)) for _ in range(count)]
    resources: list[dict[str, Any]] = []
    for i, kind in enumerate(kinds):
        deps = [
            f"[resourceId('{kinds[j]}', 'n{j}')]"
            for j in draw(st.lists(st.integers(0, count - 1), max_size=3))
            if j != i
        ]
        resources.append(
            {
                "type": kind,
                "name": f"n{i}",
                "dependsOn": deps,
                "tags": {"team": "t", "password": _SECRET},
                "properties": {"adminPassword": _SECRET, "ok": "x"},
            }
        )
    return {"contentVersion": "1.0.0.0", "resources": resources}


@given(templates())
def test_resource_order_does_not_change_the_graph(doc: dict[str, Any]) -> None:
    flipped = {**doc, "resources": list(reversed(doc["resources"]))}
    a = bicep_arm.graph_from_template(doc, Limits(), sorted(ROWS))
    b = bicep_arm.graph_from_template(flipped, Limits(), sorted(ROWS))
    assert a == b


@given(templates())
def test_no_planted_secret_reaches_the_plan(doc: dict[str, Any]) -> None:
    resources, notes = bicep_arm.graph_from_template(doc, Limits(), sorted(ROWS))
    assert _SECRET not in repr(resources) + repr(notes)
    from rule_engine.iac.model import IacGraph

    graph = IacGraph(tuple(resources), tuple(notes))
    if any(ROWS[r.native_type].kind == "role" for r in resources if r.native_type in ROWS):
        plan = build_plan(graph, ROWS, "b", "r", "2026-01-01_0000", True, "bicep", "azure")
        blob = json.dumps(plan.files) + plan.relationships + (plan.topology or "")
        assert _SECRET not in blob
