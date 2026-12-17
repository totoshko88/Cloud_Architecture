"""1.24.0: six more AWS services promoted to draw roles (roles batch 2).

Pins every vocabulary together: schema enum, ``DRAW_ROLES``, lane, scope, ``roles.yaml``,
``aws-icons.yaml``, the committed icon index and reconcile.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from rule_engine import reconcile
from rule_engine.constants import DRAW_ROLES, EXTENDED_RESOURCE_TYPES, ROLE_ALIASES
from rule_engine.draw import LANE_OF, lane_of
from rule_engine.icon_resolver import resolve_icon
from rule_engine.layout.base import ROLE_SCOPE
from rule_engine.schema import resource_errors

ROOT = Path(__file__).resolve().parents[1]
BATCH2 = ("acm", "network_firewall", "neptune", "batch", "aurora", "fargate")
#: fargate has no scope row, like ecs (it can run with or without a VPC).
SCOPE = {
    "acm": "regional", "network_firewall": "network", "neptune": "network",
    "batch": "regional", "aurora": "network",
}  # fmt: skip
LANES = {
    "acm": "platform", "network_firewall": "router", "neptune": "data", "batch": "workers",
    "aurora": "data", "fargate": "workers",
}  # fmt: skip
ROLES = yaml.safe_load((ROOT / "mappings" / "roles.yaml").read_text(encoding="utf-8"))["roles"]
AWS_ICONS = yaml.safe_load((ROOT / "mappings" / "aws-icons.yaml").read_text(encoding="utf-8"))[
    "resources"
]
INDEX = json.loads((ROOT / "mappings" / "icon-index.json").read_text(encoding="utf-8"))
SCHEMA = json.loads((ROOT / "schemas" / "inventory.schema.json").read_text(encoding="utf-8"))


def _resource(kind: str) -> dict[str, object]:
    return {
        "provider": "aws", "resource_type": kind, "native_type": "x", "id": kind, "name": kind,
        "boundary": "acct", "region": "r", "tags": {}, "config_digest": "0" * 64,
    }  # fmt: skip


def _schema_enum() -> list[str]:
    for branch in SCHEMA["properties"]["resource_type"]["anyOf"]:
        if "enum" in branch:
            return list(branch["enum"])
    raise AssertionError("no enum branch")


@pytest.mark.parametrize("role", BATCH2)
def test_role_is_known_to_every_vocabulary(role: str) -> None:
    assert role in EXTENDED_RESOURCE_TYPES and role in DRAW_ROLES
    assert role in _schema_enum()
    assert resource_errors(_resource(role)) == []
    assert lane_of(role) == LANE_OF[role] == LANES[role]
    assert role in ROLES and "aws" in ROLES[role]
    assert role in AWS_ICONS
    assert resolve_icon(role, "aws")["style_string"]
    assert role in INDEX["roles"] and "aws" in INDEX["roles"][role]
    assert INDEX["roles"][role]["aws"]["ref"]
    assert reconcile.role_of({"resource_type": role}, "aws") == role
    assert ROLE_SCOPE.get(role) == SCOPE.get(role)


def test_aurora_and_fargate_are_their_own_roles_not_aliases() -> None:
    assert "aurora" not in ROLE_ALIASES and "fargate" not in ROLE_ALIASES
    assert ROLE_SCOPE["aurora"] == ROLE_SCOPE["managed_sql"]
    assert lane_of("aurora") == lane_of("managed_sql")
    assert lane_of("fargate") == lane_of("ecs")
    assert "fargate" not in ROLE_SCOPE and "ecs" not in ROLE_SCOPE


def test_schema_enum_equals_draw_roles() -> None:
    assert set(_schema_enum()) == set(DRAW_ROLES)


def test_an_undrawn_batch2_resource_is_an_omission(tmp_path: Path) -> None:
    snap = tmp_path / "inventory-aws-a-r-2026-12-17_0000"
    snap.mkdir()
    (snap / "x.json").write_text(
        json.dumps({"service": "x", "resources": [_resource(r) for r in BATCH2]}),
        encoding="utf-8",
    )
    xml = (
        '<mxfile><diagram id="d" name="p"><mxGraphModel><root><mxCell id="0"/>'
        '<mxCell id="1" parent="0"/></root></mxGraphModel></diagram></mxfile>'
    )
    diagram = tmp_path / "d.drawio"
    diagram.write_text(xml, encoding="utf-8")
    report = reconcile.reconcile(snap, diagram, "aws", coverage_class="landscape")
    assert {o["role"] for o in report.omissions} == set(BATCH2)
