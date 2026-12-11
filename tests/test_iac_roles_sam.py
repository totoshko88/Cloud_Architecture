"""IaC phase 6: the five extended draw roles and AWS SAM in the CloudFormation reader.

Roles: ``dynamodb``, ``sns``, ``api_gateway``, ``ecs``, ``step_functions`` sit beside the
16 core roles (``constants.EXTENDED_RESOURCE_TYPES``): each has a lane, a regional
scope, an icon on AWS and Azure, and a row in ``mappings/iac-types.yaml``. SAM
(``Transform: AWS::Serverless-2016-10-31``) is read statically: event sources become
edges that run source -> function, nothing is expanded or fetched.
"""

from __future__ import annotations

import contextlib
import io
import json
import random
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine.constants import DRAW_ROLES, EXTENDED_RESOURCE_TYPES
from rule_engine.draw import LANE_OF, lane_of
from rule_engine.iac import cli as ingest_cli
from rule_engine.iac.cloudformation import parse_text
from rule_engine.iac.emit import build_plan
from rule_engine.iac.limits import Limits
from rule_engine.iac.model import IacGraph
from rule_engine.iac.typemap import load_type_map
from rule_engine.icon_resolver import resolve_icon
from rule_engine.layout.base import LANES, ROLE_SCOPE

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "iac" / "cloudformation"
LIMITS = Limits()


def _ingest(name: str, out: Path) -> None:
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        code = ingest_cli.main(
            ["--from", "cloudformation", "--input", str(FIXTURES / name), "--out", str(out)]
        )
    assert code == 0


def _edges(out: Path) -> set[tuple[str, str, str, str]]:
    rels = json.loads((out / "relationships.json").read_text(encoding="utf-8"))
    return {(r["source"], r["target"], r["kind"], r["label"]) for r in rels}


def _failures(out: Path) -> dict[str, Any]:
    (snap,) = sorted(out.glob("inventory-*"))
    data = json.loads((snap / "failures.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


#: The five roles of 1.19.0; the 1.21.0 widening is pinned in test_roles_widening_1_21_0.py.
_PHASE6_ROLES = EXTENDED_RESOURCE_TYPES[:5]


@pytest.mark.parametrize("role", _PHASE6_ROLES)
def test_extended_role_has_lane_scope_and_icons(role: str) -> None:
    assert role in DRAW_ROLES
    assert lane_of(role) in LANES
    # A regional managed service: never forced into a subnet. The table is silent on
    # these roles on purpose (listing them would reject a hand-written spec that
    # puts one in a VPC); `rule-engine-draw --topology` defaults an unlisted role
    # to regional.
    assert ROLE_SCOPE.get(role, "regional") == "regional"
    assert resolve_icon(role, "aws")["style_string"]


@pytest.mark.parametrize("role", ["dynamodb", "sns", "api_gateway", "ecs"])
def test_extended_roles_that_arm_maps_have_a_built_in_azure_icon(role: str) -> None:
    style = resolve_icon(role, "azure")["style_string"]
    assert "image=img/lib/azure2/" in style  # built in to draw.io: no icon pack needed


def test_lane_table_is_total_over_the_draw_roles() -> None:
    assert set(DRAW_ROLES) <= set(LANE_OF)


def test_every_iac_role_row_uses_a_draw_role() -> None:
    used = {
        row.role
        for provider in ("aws", "azure")
        for row in load_type_map(provider).values()
        if row.kind == "role"
    }
    assert set(_PHASE6_ROLES) <= used  # no phase-6 role is dead weight


def test_roles_fixture_draws_the_new_services_and_wires_plumbing(tmp_path: Path) -> None:
    _ingest("cfn-6-roles.yaml", tmp_path)
    assert _edges(tmp_path) == {
        ("Events", "Notifier", "via-plumbing", "routes to"),
        ("Flow", "Notifier", "reference", "uses"),
        ("Notifier", "Orders", "reference", "uses"),
        ("PublicApi", "Notifier", "via-plumbing", "routes to"),
        ("WebService", "Cluster", "reference", "uses"),
        ("WebService", "Orders", "via-plumbing", "routes to"),
    }
    reasons = {f["address"]: f["reason"] for f in _failures(tmp_path)["failures"]}
    assert reasons == {
        "RootMethod": "plumbing",
        "Sub": "plumbing",
        "TaskDef": "plumbing",
        "TaskRole": "ignored",
        "TopicPolicy": "ignored",
    }


#: A curated list of 40 common CloudFormation types (general knowledge of typical
#: stacks, the CloudFormation twin of the Terraform and ARM lists; not a corpus).
COMMON_40_CFN = (
    "AWS::EC2::Instance AWS::EC2::VPC AWS::EC2::Subnet AWS::EC2::SecurityGroup AWS::S3::Bucket "
    "AWS::ElasticLoadBalancingV2::LoadBalancer AWS::ElasticLoadBalancingV2::TargetGroup "
    "AWS::ElasticLoadBalancingV2::Listener AWS::RDS::DBInstance AWS::Lambda::Function "
    "AWS::IAM::Role AWS::Route53::RecordSet AWS::Route53::HostedZone "
    "AWS::CloudFront::Distribution AWS::SQS::Queue AWS::SNS::Topic AWS::DynamoDB::Table "
    "AWS::EKS::Cluster AWS::ElastiCache::CacheCluster AWS::SecretsManager::Secret "
    "AWS::EFS::FileSystem AWS::WAFv2::WebACL AWS::AutoScaling::AutoScalingGroup "
    "AWS::EC2::LaunchTemplate AWS::EC2::RouteTable AWS::EC2::SubnetRouteTableAssociation "
    "AWS::EC2::InternetGateway AWS::EC2::NatGateway AWS::EC2::EIP AWS::KMS::Key "
    "AWS::Logs::LogGroup AWS::CloudWatch::Alarm AWS::ECS::Cluster AWS::ECS::Service "
    "AWS::ECS::TaskDefinition AWS::ApiGateway::RestApi AWS::RDS::DBCluster AWS::IAM::Policy "
    "AWS::CloudFormation::Stack AWS::Events::Rule"
).split()


def test_common_cloudformation_types_are_handled() -> None:
    """Before the extended roles: 15 drawn, 33 with a row. Now 20 and 39."""
    rows = load_type_map("aws")
    assert len(COMMON_40_CFN) == len(set(COMMON_40_CFN)) == 40
    drawn = [t for t in COMMON_40_CFN if t in rows and rows[t].kind == "role"]
    assert len(drawn) == 20, drawn
    assert [t for t in COMMON_40_CFN if t not in rows] == ["AWS::Events::Rule"]


# --------------------------------------------------------------------------- #
# SAM
# --------------------------------------------------------------------------- #


def test_sam_event_sources_run_into_the_function_and_policies_run_out(tmp_path: Path) -> None:
    _ingest("sam-1-serverless.yaml", tmp_path)
    assert _edges(tmp_path) == {
        ("Alerts", "Handler", "event", "triggers"),
        ("Http", "Handler", "event", "triggers"),
        ("Jobs", "Handler", "event", "triggers"),
        ("RestApi", "Handler", "event", "triggers"),
        ("Uploads", "Handler", "event", "triggers"),
        ("Workflow", "Handler", "reference", "uses"),
        ("Handler", "Table", "reference", "uses"),
        ("Reporter", "Table", "reference", "uses"),  # from Globals.Function only
    }


def test_sam_notes_and_not_drawn_resources(tmp_path: Path) -> None:
    _ingest("sam-1-serverless.yaml", tmp_path)
    failures = _failures(tmp_path)
    reasons = {f["address"]: f["reason"] for f in failures["failures"]}
    assert reasons == {
        "Deps": "ignored",  # a layer is not a node
        "Events": "unmapped",  # a Kinesis stream has no role yet
        "Shared": "opaque-nested-stack",  # AWS::Serverless::Application is never fetched
    }
    notes = {(n["address"], n["reason"]) for n in failures["notes"]}
    assert notes == {("", "transform-not-expanded"), ("Reporter", "implicit-api")}
    detail = next(n["detail"] for n in failures["notes"] if n["reason"] == "implicit-api")
    assert "Path" not in detail and "/report" not in detail  # fixed phrase, no template text


def test_sam_in_a_transform_list_and_an_unresolved_event_source(tmp_path: Path) -> None:
    _ingest("sam-2-list-transform.json", tmp_path)
    assert _edges(tmp_path) == {
        ("Api", "Worker", "event", "triggers"),
        ("Queue", "Worker", "event", "triggers"),
    }
    notes = {(n["address"], n["reason"], n["detail"]) for n in _failures(tmp_path)["notes"]}
    assert ("Worker", "unresolved-reference", "NoSuchTopic") in notes
    assert not any(r == "implicit-api" for _, r, _ in notes)


def test_another_transform_keeps_the_plain_note() -> None:
    text = "Transform: AWS::Include\nResources:\n  Q:\n    Type: AWS::SQS::Queue\n"
    _, notes = parse_text(text, "t.yaml", LIMITS)
    (note,) = [n for n in notes if n.reason == "transform-not-expanded"]
    assert note.detail == "Transform is not applied"


def test_a_function_never_feeds_itself_and_event_names_leave_refs() -> None:
    text = """
Transform: AWS::Serverless-2016-10-31
Resources:
  Q:
    Type: AWS::SQS::Queue
  F:
    Type: AWS::Serverless::Function
    Properties:
      Events:
        Poll: {Type: SQS, Properties: {Queue: !GetAtt Q.Arn}}
        Self: {Type: SNS, Properties: {Topic: !Ref F}}
      Policies:
        - SQSPollerPolicy: {QueueName: !GetAtt Q.QueueName}
"""
    resources, _ = parse_text(text, "t.yaml", LIMITS)
    fn = next(r for r in resources if r.address == "F")
    assert fn.fed_by == ("Q",)
    assert fn.refs == ()  # the queue is an event source, so it is not also a "uses" edge


def test_sam_globals_only_add_references_for_their_own_type() -> None:
    text = """
Transform: AWS::Serverless-2016-10-31
Globals:
  Function:
    Environment: {Variables: {T: !Ref Table}}
  Api:
    Cors: !Ref Table
Resources:
  Table:
    Type: AWS::Serverless::SimpleTable
  F:
    Type: AWS::Serverless::Function
  S:
    Type: AWS::Serverless::StateMachine
"""
    resources, _ = parse_text(text, "t.yaml", LIMITS)
    by = {r.address: r for r in resources}
    assert by["F"].refs == ("Table",)
    assert by["S"].refs == ()


# --------------------------------------------------------------------------- #
# Properties
# --------------------------------------------------------------------------- #

_EVENT_PROP = {
    "Api": ("AWS::Serverless::Api", "RestApiId"),
    "HttpApi": ("AWS::Serverless::HttpApi", "ApiId"),
    "SQS": ("AWS::SQS::Queue", "Queue"),
    "SNS": ("AWS::SNS::Topic", "Topic"),
    "S3": ("AWS::S3::Bucket", "Bucket"),
}


@st.composite
def _sam_templates(draw: st.DrawFn) -> dict[str, Any]:
    kinds = draw(st.lists(st.sampled_from(sorted(_EVENT_PROP)), min_size=1, max_size=5))
    resources: dict[str, Any] = {}
    events: dict[str, Any] = {}
    for i, kind in enumerate(kinds):
        rtype, prop = _EVENT_PROP[kind]
        resources[f"Src{i}"] = {"Type": rtype}
        target: Any = (
            {"Ref": f"Src{i}"} if draw(st.booleans()) else {"Fn::GetAtt": [f"Src{i}", "Arn"]}
        )
        events[f"E{i}"] = {"Type": kind, "Properties": {prop: target}}
    resources["Fn"] = {"Type": "AWS::Serverless::Function", "Properties": {"Events": events}}
    return {"Transform": "AWS::Serverless-2016-10-31", "Resources": resources}


@given(template=_sam_templates(), seed=st.integers(0, 10_000))
def test_sam_event_edges_run_source_to_function_in_any_order(
    template: dict[str, Any], seed: int
) -> None:
    def edges_of(doc: dict[str, Any]) -> list[tuple[str, str, str]]:
        resources, _ = parse_text(json.dumps(doc), "t.json", LIMITS)
        graph = IacGraph(resources=tuple(resources))
        plan = build_plan(graph, load_type_map("aws"), "b", "r", "2026-01-01_0000")
        return [(e["source"], e["target"], e["kind"]) for e in json.loads(plan.relationships)]

    expected = sorted((f"Src{i}", "Fn", "event") for i in range(len(template["Resources"]) - 1))
    assert edges_of(template) == expected
    events = list(template["Resources"]["Fn"]["Properties"]["Events"].items())
    random.Random(seed).shuffle(events)
    template["Resources"]["Fn"]["Properties"]["Events"] = dict(events)
    assert edges_of(template) == expected
