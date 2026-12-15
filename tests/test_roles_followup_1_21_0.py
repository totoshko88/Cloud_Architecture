"""1.21.0 roles follow-up: mediaconvert / polly / ops_agent, solution_*, Fargate, kms waiver.

Pins the three vocabularies (``roles.yaml``, ``aws-icons.yaml``, schema / reconcile) together
and the acceptance case A1: an agentic inventory validates against the schema and every
resource is visible to ``rule-engine-reconcile``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from rule_engine import reconcile
from rule_engine.constants import (
    DRAW_ROLES,
    EXTENDED_RESOURCE_TYPES,
    ROLE_ALIASES,
    is_external_type,
    is_solution_type,
)
from rule_engine.draw import lane_of
from rule_engine.icon_resolver import resolve_icon
from rule_engine.layout.base import ROLE_SCOPE
from rule_engine.schema import resource_errors

ROOT = Path(__file__).resolve().parents[1]
ROLES = yaml.safe_load((ROOT / "mappings" / "roles.yaml").read_text(encoding="utf-8"))["roles"]
AWS_ICONS = yaml.safe_load((ROOT / "mappings" / "aws-icons.yaml").read_text(encoding="utf-8"))[
    "resources"
]


def _resource(kind: str, name: str | None = None) -> dict[str, object]:
    return {
        "provider": "aws",
        "resource_type": kind,
        "native_type": "x",
        "id": name or kind,
        "name": name or kind,
        "boundary": "acct",
        "region": "r",
        "tags": {},
        "config_digest": "0" * 64,
    }


# --- new roles and the ops_agent alias ---------------------------------------------


@pytest.mark.parametrize(
    "role", ["mediaconvert", "polly", "ops_agent", "devops_agent", "appconfig"]
)
def test_role_is_a_draw_role_with_schema_lane_and_icon(role: str) -> None:
    assert role in EXTENDED_RESOURCE_TYPES
    assert resource_errors(_resource(role)) == []
    assert lane_of(role)
    assert resolve_icon(role, "aws")["style_string"]
    assert reconcile.role_of({"resource_type": role}, "aws") == role


def test_ops_agent_is_canonical_and_devops_agent_is_an_alias_of_the_same_glyph() -> None:
    assert ROLE_ALIASES == {"devops_agent": "ops_agent"}
    assert lane_of("ops_agent") == lane_of("devops_agent")
    assert ROLE_SCOPE["ops_agent"] == ROLE_SCOPE["devops_agent"] == "regional"
    assert AWS_ICONS["ops_agent"]["style"] == AWS_ICONS["devops_agent"]["style"]
    assert "Arch_AWS-DevOps-Agent_48" in AWS_ICONS["ops_agent"]["style"]
    assert ROLES["ops_agent"]["aws"] == ROLES["devops_agent"]["aws"]


def test_either_agent_name_covers_the_other_when_its_glyph_is_drawn() -> None:
    index = reconcile._reverse_role_index("aws")
    sig = reconcile._mapping_style_signatures("aws")["ops_agent"]
    assert {"ops_agent", "devops_agent"} <= index[sig]


def test_mediaconvert_and_polly_stay_regional() -> None:
    assert ROLE_SCOPE["mediaconvert"] == ROLE_SCOPE["polly"] == "regional"


# --- solution_* untyped components -------------------------------------------------


@pytest.mark.parametrize("kind", ["solution_agent", "solution_code", "solution_workflow"])
def test_solution_types_pass_the_schema_without_a_role(kind: str) -> None:
    assert resource_errors(_resource(kind)) == []
    assert is_solution_type(kind) and not is_external_type(kind)
    assert reconcile.role_of({"resource_type": kind}, "aws") is None


@pytest.mark.parametrize("kind", ["solution_", "Solution_agent", "solution-agent", "solutionagent"])
def test_malformed_solution_types_fail_the_schema(kind: str) -> None:
    assert resource_errors(_resource(kind))
    assert not is_solution_type(kind)


def test_aws_context_is_not_a_role_and_must_be_typed_solution_context() -> None:
    # No AWS service has this name and the pack has no glyph for it (research/44):
    # a look-alike role would be a substitution. The owner types it ``solution_context``.
    assert resource_errors(_resource("aws_context"))
    assert resource_errors(_resource("solution_context")) == []


# --- Fargate credit ----------------------------------------------------------------


def test_fargate_glyph_credits_the_ecs_role() -> None:
    index = reconcile._reverse_role_index("aws")
    for role in ("fargate", "container_apps"):
        sig = reconcile._mapping_style_signatures("aws")[role]
        assert "ecs" in index[sig], role


# --- roles consistency -------------------------------------------------------------

#: Roles with an ``aws`` query in roles.yaml that are NOT draw roles, each reviewed.
#: Adding a role to one of these sets, or to DRAW_ROLES, is a deliberate edit.
_ALIASES_OR_CROSS_PROVIDER_NAMES = {
    "app_gateway", "app_service", "block_volume", "certificate_manager", "compute",
    "container_apps", "container_registry", "data_science", "elasticsearch_service",
    "firewall", "load_balancer", "log_analytics", "logging", "managed_mysql", "monitoring",
}  # fmt: skip
_RESOURCE_ICONS_AND_STRUCTURE = {
    "actor", "users", "principal", "saas", "on_prem_app", "policy", "resource", "vpc",
    "vpc_peering", "internet_gateway", "nat_gateway", "egress_only_igw", "transit_gateway",
    "vpn_gateway", "route_table", "ec2_instance", "lambda_function", "rds_instance",
    "s3_bucket", "s3_bucket_with_objects",
}  # fmt: skip
#: AWS services with a glyph that no spec can place through ``rule-engine-draw`` or the schema
#: yet, each deferred for a stated reason (1.23.0 PR4 promoted the other nine, see
#: tests/test_roles_batch1_1_23_0.py):
#: acm / network_firewall / direct_connect / neptune: need a scope and placement decision
#: (certificate is configuration of another service; firewall / DX are VPC-edge devices);
#: aurora / fargate: the project has no alias convention (Fargate is credited to ``ecs`` by
#: glyph only), so promoting them would invent one; batch, organizations: lane and scope open
#: (organization-level services need an organization boundary).
_SERVICES_NOT_YET_DRAWABLE = {
    "acm", "aurora", "batch", "direct_connect", "fargate", "neptune", "network_firewall",
    "organizations",
}  # fmt: skip


def test_aws_query_roles_outside_draw_roles_are_an_explicit_reviewed_list() -> None:
    groups = (
        _ALIASES_OR_CROSS_PROVIDER_NAMES,
        _RESOURCE_ICONS_AND_STRUCTURE,
        _SERVICES_NOT_YET_DRAWABLE,
    )
    assert sum(len(g) for g in groups) == len(set().union(*groups)), "a role is in two groups"
    outside = {r for r, q in ROLES.items() if "aws" in q and r not in DRAW_ROLES}
    assert outside == set().union(*groups)


def test_every_draw_role_has_a_roles_row_and_an_aws_icon_except_the_containers() -> None:
    for role in DRAW_ROLES:
        if role in ("boundary", "network_boundary"):
            continue
        assert role in ROLES, role
        assert role in AWS_ICONS, role


# --- kms default waiver ------------------------------------------------------------


def _snapshot(tmp_path: Path, kinds: list[str]) -> Path:
    snap = tmp_path / "inventory-aws-a-r-2026-12-11_0000"
    snap.mkdir()
    resources = [_resource(k, f"{k}-1") for k in kinds]
    (snap / "mix.json").write_text(
        json.dumps({"service": "mix", "resources": resources}), encoding="utf-8"
    )
    return snap


def _diagram(tmp_path: Path, roles: list[str], companion: str = "") -> Path:
    cells = []
    for i, role in enumerate(roles):
        style = resolve_icon(role, "aws")["style_string"].replace('"', "&quot;")
        cells.append(
            f'<mxCell id="n{i}" value="{role}" style="{style}" vertex="1" parent="1">'
            f'<mxGeometry x="{i * 100}" y="0" width="78" height="78" as="geometry"/></mxCell>'
        )
    xml = (
        '<mxfile><diagram id="d" name="p"><mxGraphModel><root><mxCell id="0"/>'
        '<mxCell id="1" parent="0"/>' + "".join(cells) + "</root></mxGraphModel></diagram></mxfile>"
    )
    path = tmp_path / "d.drawio"
    path.write_text(xml, encoding="utf-8")
    if companion:
        (tmp_path / "d.diagram.md").write_text(companion, encoding="utf-8")
    return path


def test_an_undrawn_kms_is_waived_by_default_and_the_waiver_is_reported(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, ["object_store", "kms"])
    diagram = _diagram(tmp_path, ["object_store"])
    report = reconcile.reconcile(snap, diagram, "aws", coverage_class="landscape")
    assert report.omissions == []
    assert report.eligible
    assert [e["role"] for e in report.exempted] == ["kms"]
    assert report.to_dict()["exempted"][0]["reason"]


def test_the_default_waiver_is_only_for_kms(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, ["object_store", "ecr"])
    diagram = _diagram(tmp_path, ["object_store"])
    report = reconcile.reconcile(snap, diagram, "aws", coverage_class="landscape")
    assert [o["role"] for o in report.omissions] == ["ecr"]
    assert report.exempted == []


def test_a_drawn_kms_is_matched_not_waived(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, ["kms"])
    diagram = _diagram(tmp_path, ["kms"])
    report = reconcile.reconcile(snap, diagram, "aws", coverage_class="landscape")
    assert report.omissions == [] and report.exempted == []


# --- A1: agentic inventory ---------------------------------------------------------

AGENTIC = [
    "bedrock_agentcore",
    "bedrock_guardrails",
    "bedrock_kb",
    "llm_platform",
    "opensearch",
    "mediaconvert",
    "polly",
    "ops_agent",
    "appconfig",
    "external_user",
    "external_idp",
    "solution_agent",
    "solution_workflow",
]


def test_an_agentic_inventory_validates_and_every_resource_is_visible(tmp_path: Path) -> None:
    for kind in AGENTIC:
        assert resource_errors(_resource(kind)) == [], kind
    snap = _snapshot(tmp_path, AGENTIC)
    typed = [k for k in AGENTIC if not (is_external_type(k) or is_solution_type(k))]
    # Reuse the guardrails / KB glyph for the diagram: roles that share a glyph cover each other.
    diagram = _diagram(tmp_path, typed)
    report = reconcile.reconcile(snap, diagram, "aws", coverage_class="landscape")
    assert report.enumerated_count == len(AGENTIC)
    assert report.roleless == []
    assert len(report.external) == 2 and len(report.solution) == 2
    assert report.omissions == []
    assert report.to_dict()["solution_count"] == 2
