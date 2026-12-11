"""1.21.0 AWS roles widening (FB-FDE-5, FB-FDE-11) and the workspace root (FB-HM-8).

Three vocabularies had drifted apart: ``mappings/roles.yaml``, ``aws-icons.yaml`` and
the schema / reconcile role set. These tests pin them together again, and pin that a
role in ``roles.yaml`` with an ``aws`` query resolves from an empty directory.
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
    RESOURCE_TYPES,
    is_external_type,
)
from rule_engine.draw import lane_of
from rule_engine.icon_resolver import UnresolvedTypeError, resolve_icon
from rule_engine.layout.base import LANES, ROLE_SCOPE
from rule_engine.mapping_tree import WORKSPACE_ENV, overlay_dirs, workspace_root
from rule_engine.schema import resource_errors

ROOT = Path(__file__).resolve().parents[1]
ROLES = yaml.safe_load((ROOT / "mappings" / "roles.yaml").read_text(encoding="utf-8"))["roles"]

#: The roles added to ``EXTENDED_RESOURCE_TYPES`` in 1.21.0.
WIDENED = (
    "bedrock_agentcore",
    "kms",
    "ecr",
    "cloudwatch",
    "cloudtrail",
    "vpc_endpoint",
    "iam",
    "opensearch",
    "bedrock_guardrails",
    "bedrock_kb",
    "security_hub",
    "resilience_hub",
    "devops_agent",
    "trusted_advisor",
)

#: Cross-provider role names whose ``aws`` query named a look-alike service. The query
#: was dropped (decision in the commit message), so no AWS icon is claimed for them.
DROPPED_AWS_QUERY = ("bastion", "cognitive_services", "spanner", "bigquery")


def _resource(resource_type: str) -> dict[str, object]:
    return {
        "provider": "aws",
        "resource_type": resource_type,
        "native_type": "x",
        "id": "x-1",
        "name": "x",
        "boundary": "acct",
        "region": "r",
        "tags": {},
        "config_digest": "0" * 64,
    }


# --- vocabularies ------------------------------------------------------------------


def test_widened_roles_are_extended_draw_roles() -> None:
    assert set(WIDENED) <= set(EXTENDED_RESOURCE_TYPES)
    assert not set(EXTENDED_RESOURCE_TYPES) & set(RESOURCE_TYPES)
    assert len(set(EXTENDED_RESOURCE_TYPES)) == len(EXTENDED_RESOURCE_TYPES)
    assert set(DRAW_ROLES) <= set(ROLES), "every draw role needs a roles.yaml entry"


@pytest.mark.parametrize("role", WIDENED)
def test_widened_role_is_accepted_by_schema_and_reconcile(role: str) -> None:
    assert resource_errors(_resource(role)) == []
    assert reconcile.role_of({"resource_type": role}, "aws") == role


@pytest.mark.parametrize("role", WIDENED)
def test_widened_role_has_a_lane_and_a_48px_aws_icon(role: str) -> None:
    assert lane_of(role) in LANES
    style = resolve_icon(role, "aws")["style_string"]
    assert "/48/" in style or "_48.svg" in style, style


def test_one_agentcore_role_not_one_per_sub_service() -> None:
    assert not [
        r for r in DRAW_ROLES if r.startswith("bedrock_agentcore") and r != "bedrock_agentcore"
    ]


def test_role_scope_rows_keep_vpc_placeable_roles_out() -> None:
    # vpc_endpoint is network plumbing (PrivateLink): it belongs inside the VPC.
    assert ROLE_SCOPE["vpc_endpoint"] == "network"
    # Roles a spec may legally place inside a VPC or the account frame stay unlisted.
    for role in ("bedrock_agentcore", "cloudwatch", "iam"):
        assert role not in ROLE_SCOPE
    for role in (
        "kms",
        "cloudtrail",
        "bedrock_guardrails",
        "bedrock_kb",
        "security_hub",
        "resilience_hub",
        "trusted_advisor",
        "devops_agent",
    ):
        assert ROLE_SCOPE[role] == "regional"


# --- external actors ---------------------------------------------------------------


@pytest.mark.parametrize("kind", ["external_actor", "external_idp", "external_cicd", "external_x1"])
def test_external_resource_types_pass_the_schema_without_a_role(kind: str) -> None:
    assert resource_errors(_resource(kind)) == []
    assert is_external_type(kind)
    assert reconcile.role_of({"resource_type": kind}, "aws") is None


@pytest.mark.parametrize(
    "kind", ["external_", "External_Actor", "external-actor", "externalactor", "solution_agent"]
)
def test_other_unknown_types_still_fail_the_schema(kind: str) -> None:
    assert resource_errors(_resource(kind))
    assert not is_external_type(kind)


def test_reconcile_counts_external_actors_apart_from_role_less_resources(tmp_path: Path) -> None:
    snap = tmp_path / "inventory-aws-a-r-2026-12-10_0000"
    snap.mkdir()
    resources = [
        _resource("external_idp") | {"id": "idp", "name": "idp"},
        _resource("mystery_thing") | {"id": "m", "name": "m"},
    ]
    (snap / "ext.json").write_text(
        json.dumps({"service": "ext", "resources": resources}), encoding="utf-8"
    )
    diagram = ROOT / "examples/aws/01-aws-agent-platform.drawio"
    report = reconcile.reconcile(snap, diagram, "aws", coverage_class="flow")
    assert report.external == ["idp"]
    assert report.roleless == ["m"]
    assert report.to_dict()["external_count"] == 1
    assert report.omissions == []


# --- role resolution ---------------------------------------------------------------


def test_every_role_with_an_aws_query_resolves_from_an_empty_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(WORKSPACE_ENV, raising=False)
    monkeypatch.delenv("RULE_ENGINE_ASSET_ROOT", raising=False)
    failures = []
    for role, queries in ROLES.items():
        if "aws" not in queries:
            continue
        try:
            assert resolve_icon(role, "aws")["style_string"]
        except UnresolvedTypeError:
            failures.append(role)
    assert failures == []


@pytest.mark.parametrize("role", DROPPED_AWS_QUERY)
def test_a_look_alike_aws_query_was_dropped_not_kept(role: str) -> None:
    assert "aws" not in ROLES[role]
    with pytest.raises(UnresolvedTypeError):
        resolve_icon(role, "aws")


# --- RULE_ENGINE_WORKSPACE ---------------------------------------------------------


def test_workspace_env_selects_the_overlay_without_a_chdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    (ws / "mappings" / "local").mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv(WORKSPACE_ENV, raising=False)
    assert workspace_root() == elsewhere
    assert (ws / "mappings" / "local").resolve() not in [p.resolve() for p in overlay_dirs()]
    monkeypatch.setenv(WORKSPACE_ENV, str(ws))
    assert workspace_root() == ws
    assert (ws / "mappings" / "local").resolve() in [p.resolve() for p in overlay_dirs()]


def test_an_empty_workspace_variable_means_the_current_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(WORKSPACE_ENV, "")
    assert workspace_root() == tmp_path


def test_a_workspace_only_role_resolves_from_another_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = tmp_path / "ws" / "mappings" / "local"
    local.mkdir(parents=True)
    (local / "roles.yaml").write_text("roles:\n  acme_widget:\n    aws: Lambda\n", encoding="utf-8")
    (local / "aws-icons.yaml").write_text(
        yaml.safe_dump(
            {
                "resources": {
                    "acme_widget": {
                        "icon_id": "aws.acme",
                        "brand_hex": "#ED7100",
                        "style": "image;image=assets/vendor/acme.svg",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv(WORKSPACE_ENV, raising=False)
    with pytest.raises(UnresolvedTypeError):
        resolve_icon("acme_widget", "aws")
    monkeypatch.setenv(WORKSPACE_ENV, str(tmp_path / "ws"))
    assert resolve_icon("acme_widget", "aws")["style_string"].endswith("assets/vendor/acme.svg")
