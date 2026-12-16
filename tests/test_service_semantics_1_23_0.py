"""1.23.0 PR B1: service vocabulary, ``caption-icon-match`` and ``step-target-drawn``
(FB-112, FB-124). Both rules are WARNING and silent on anything the vocabulary does not name.
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest
import yaml

from rule_engine import service_names
from rule_engine.cli import parse_artifacts
from rule_engine.icon_resolver import resolve_icon
from rule_engine.linter import (
    RULE_CAPTION_ICON_MATCH,
    RULE_SEVERITIES,
    RULE_STEP_TARGET_DRAWN,
    Severity,
    _check_caption_icon_match,
    _check_step_target_drawn,
    lint,
)

ROOT = Path(__file__).resolve().parents[1]
ALIASES = yaml.safe_load((ROOT / "mappings" / "service-aliases.yaml").read_text(encoding="utf-8"))
ROLES = yaml.safe_load((ROOT / "mappings" / "roles.yaml").read_text(encoding="utf-8"))["roles"]
TITLE = "aws Orders — 123456789012 / eu-west-1 | 2026-12-16 | v1"


def _style(role: str, provider: str = "aws") -> str:
    return str(resolve_icon(role, provider)["style_string"])


def build(
    nodes: list[tuple[str, str, str]],
    flow: list[str] | None = None,
    provider: str = "aws",
    title: str = TITLE,
) -> str:
    """A one-page diagram: ``(id, label, role)`` nodes in a row, one edge per neighbour pair."""
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    cells.append(
        f'<mxCell id="title" value={quoteattr(title)} style="text;html=1;fontSize=14" '
        'vertex="1" parent="1"><mxGeometry x="10" y="10" width="600" height="30" as="geometry"/>'
        "</mxCell>"
    )
    for i, (nid, label, role) in enumerate(nodes):
        cells.append(
            f"<mxCell id={quoteattr(nid)} value={quoteattr(label)} "
            f'style={quoteattr(_style(role, provider))} vertex="1" parent="1">'
            f'<mxGeometry x="{100 + 220 * i}" y="100" width="78" height="78" as="geometry"/></mxCell>'
        )
    for i in range(len(nodes) - 1):
        cells.append(
            f'<mxCell id="e{i}" value="{i + 1}" style="edgeStyle=orthogonalEdgeStyle;endArrow=open" '
            f'edge="1" parent="1" source={quoteattr(nodes[i][0])} target={quoteattr(nodes[i + 1][0])}>'
            '<mxGeometry relative="1" as="geometry"/></mxCell>'
        )
    if flow is not None:
        text = "Flow\n" + "\n".join(flow)
        cells.append(
            f'<mxCell id="flow" value={quoteattr(text)} style="text;html=0;whiteSpace=wrap" '
            'vertex="1" parent="1"><mxGeometry x="900" y="100" width="300" height="200" '
            'as="geometry"/></mxCell>'
        )
    return (
        '<mxfile><diagram name="p"><mxGraphModel gridSize="10"><root>'
        + "".join(cells)
        + "</root></mxGraphModel></diagram></mxfile>"
    )


def artifact(tmp_path: Path, xml: str):
    path = tmp_path / "d.drawio"
    path.write_text(xml, encoding="utf-8")
    (arts,) = parse_artifacts(str(path))
    return arts


def hits(tmp_path: Path, xml: str, rule: str) -> list[dict]:
    result = lint(artifact(tmp_path, xml))
    return [f for f in result["findings"] if f["rule"] == rule]


# --- vocabulary --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("caption", "role"),
    [
        ("Amazon S3", "object_store"),
        ("S3 bucket", "object_store"),
        ("AWS Lambda", "serverless_fn"),
        ("ALB-az1", "lb"),
        ("ALB (public)", "lb"),
        ("RDS primary", "managed_sql"),
        ("Route 53", "dns"),
        ("Route53", "dns"),
        ("Azure Blob Storage", "object_store"),
        ("Google Cloud Storage", "object_store"),
        ("Queues", None),
        ("Amazon SQS", "message_queue"),
        ("SQS<br>orders", "message_queue"),
        ("Virtual Machines", "compute_instance"),
        ("CloudFront", "cdn"),
    ],
)
def test_caption_roles_known_names(caption: str, role: str | None) -> None:
    got = service_names.caption_roles(caption)
    assert (role in got) if role else not got


@pytest.mark.parametrize(
    "caption",
    ["Orders API", "ECS on Fargate", "", "Payments service", "Slack", "Users", "Lambda@Edge cache"],
)
def test_caption_roles_unknown_names_map_to_nothing(caption: str) -> None:
    assert not service_names.caption_roles(caption)


def test_step_terms_whole_words_and_longest_first() -> None:
    names = [n for n, _ in service_names.step_terms("2. Route 53 resolves, ALB sends to SQS")]
    assert names == ["alb", "route 53", "sqs"]
    assert not service_names.step_terms("3. The nation state balances")
    # a longer name hides the shorter one inside it
    assert [n for n, _ in service_names.step_terms("1. network load balancer")] == [
        "network load balancer"
    ]


def test_alias_data_is_consistent_with_roles() -> None:
    for entry in ALIASES["aliases"]:
        for role in entry["roles"]:
            assert role in ROLES, role
        assert entry["names"], entry
    heads = {e["roles"][0] for e in ALIASES["aliases"] if e.get("derive", True)}
    for head in heads:
        row = ROLES[head]
        assert any(isinstance(row.get(p), str) for p in ("aws", "azure", "gcp", "oci")), head


def test_derived_names_come_from_role_queries() -> None:
    names = {t.name for t in service_names.service_terms()}
    # `Simple Storage Service` (aws), `Storage Accounts` (azure) and the oci slug are queries
    for expected in (
        "simple storage service",
        "storage accounts",
        "object storage",
        "cdn profiles",
    ):
        assert expected in names


def test_no_derived_name_is_a_bare_generic_word() -> None:
    names = {t.name for t in service_names.service_terms()}
    assert not names & {"compute", "events", "server", "client", "user", "users"}


# --- caption-icon-match ------------------------------------------------------------


def test_positive_control_icon_and_caption_disagree(tmp_path: Path) -> None:
    xml = build([("q", "Lambda", "message_queue"), ("f", "Function", "serverless_fn")])
    (found,) = hits(tmp_path, xml, RULE_CAPTION_ICON_MATCH)
    assert found["severity"] == Severity.WARNING.value or found["severity"] == "WARNING"
    assert "q" in found["offenders"]
    assert "icon-is:message_queue" in found["reason"]
    assert "caption-names:" in found["reason"]


def test_negative_control_matching_icons_are_silent(tmp_path: Path) -> None:
    xml = build(
        [
            ("a", "Amazon SQS", "message_queue"),
            ("b", "ALB-az1", "lb"),
            ("c", "S3 bucket", "object_store"),
            ("d", "RDS primary", "managed_sql"),
        ]
    )
    assert not hits(tmp_path, xml, RULE_CAPTION_ICON_MATCH)


def test_negative_control_custom_caption_is_silent(tmp_path: Path) -> None:
    xml = build([("a", "Orders API", "message_queue"), ("b", "ECS on Fargate", "lb")])
    assert not hits(tmp_path, xml, RULE_CAPTION_ICON_MATCH)


def test_related_roles_in_one_entry_are_not_a_mismatch(tmp_path: Path) -> None:
    # an Aurora glyph captioned RDS, a Fargate glyph captioned ECS (`covers:`)
    xml = build([("a", "RDS", "aurora"), ("b", "ECS", "fargate"), ("c", "Cognito", "cognito")])
    assert not hits(tmp_path, xml, RULE_CAPTION_ICON_MATCH)


def test_node_reported_by_icon_honesty_is_skipped(tmp_path: Path) -> None:
    art = artifact(tmp_path, build([("q", "Lambda", "message_queue")]))
    assert _check_caption_icon_match(art)
    art.icon_honesty = ["q:closest-icon"]
    assert not _check_caption_icon_match(art)


def test_c4_and_nondiagram_artifacts_are_skipped(tmp_path: Path) -> None:
    art = artifact(tmp_path, build([("q", "Lambda", "message_queue")]))
    assert _check_caption_icon_match(art)
    art.diagram_type = "c4-container"
    assert not _check_caption_icon_match(art)
    assert not _check_step_target_drawn(art)
    art.diagram_type = None
    art.kind = "document"
    assert not _check_caption_icon_match(art)


# --- step-target-drawn -------------------------------------------------------------


def test_positive_control_step_names_an_undrawn_service(tmp_path: Path) -> None:
    xml = build(
        [("a", "Amazon SQS", "message_queue"), ("b", "Lambda", "serverless_fn")],
        flow=["1. Route 53 resolves the name", "2. SQS delivers to Lambda"],
    )
    (found,) = hits(tmp_path, xml, RULE_STEP_TARGET_DRAWN)
    assert found["offenders"] == ["step-1"]
    assert found["reason"] == "step-1:route 53"


def test_negative_control_every_named_service_is_drawn(tmp_path: Path) -> None:
    xml = build(
        [("a", "DNS", "dns"), ("b", "Amazon SQS", "message_queue"), ("c", "x", "serverless_fn")],
        flow=["1. Route 53 resolves the name", "2. SQS delivers to Lambda"],
    )
    assert not hits(tmp_path, xml, RULE_STEP_TARGET_DRAWN)


def test_a_caption_that_contains_the_service_name_draws_it(tmp_path: Path) -> None:
    xml = build(
        [("a", "EventBridge schedules", "application"), ("b", "Lambda ETL", "application")],
        flow=["1. EventBridge starts Lambda", "2. Route 53 answers"],
    )
    (found,) = hits(tmp_path, xml, RULE_STEP_TARGET_DRAWN)
    assert found["reason"] == "step-2:route 53"


def test_not_drawn_steps_and_prose_without_services_are_skipped(tmp_path: Path) -> None:
    xml = build(
        [("a", "Amazon SQS", "message_queue"), ("b", "Lambda", "serverless_fn")],
        flow=["1. Route 53 resolves the name (not drawn)", "2. The user waits"],
    )
    assert not hits(tmp_path, xml, RULE_STEP_TARGET_DRAWN)


def test_no_flow_cell_is_silent(tmp_path: Path) -> None:
    assert not hits(tmp_path, build([("a", "Amazon SQS", "message_queue")]), RULE_STEP_TARGET_DRAWN)


# --- registry ----------------------------------------------------------------------


def test_rules_are_warnings_only() -> None:
    assert RULE_SEVERITIES[RULE_CAPTION_ICON_MATCH] == Severity.WARNING
    assert RULE_SEVERITIES[RULE_STEP_TARGET_DRAWN] == Severity.WARNING
