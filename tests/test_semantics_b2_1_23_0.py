"""1.23.0 PR B2: ``multi-az-service-duplicated`` (with ``zonal-outside-az``) and
``implausible-flow`` (FB-112). Both are WARNING and silent when a role is unresolved.
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest
import yaml

from rule_engine import service_names, service_scope
from rule_engine.cli import parse_artifacts
from rule_engine.icon_resolver import load_mapping, resolve_icon
from rule_engine.linter import (
    RULE_IMPLAUSIBLE_FLOW,
    RULE_MULTI_AZ_SERVICE_DUPLICATED,
    RULE_SEVERITIES,
    Severity,
    lint,
)

ROOT = Path(__file__).resolve().parents[1]
ROLES = yaml.safe_load((ROOT / "mappings" / "roles.yaml").read_text(encoding="utf-8"))["roles"]
TITLE = "aws Orders — 123456789012 / eu-west-1 | 2026-12-16 | v1"
CONTAINERS = load_mapping("aws")["containers"]

# (id, kind, x, y, w, h)
Container = tuple[str, str, int, int, int, int]
# (id, label, role, x, y)
Node = tuple[str, str, str, int, int]
# (id, source, target, label)
EdgeRow = tuple[str, str, str, str]


def build(
    nodes: list[Node],
    containers: list[Container],
    edges: list[EdgeRow] | None = None,
    flow: list[str] | None = None,
    title: str = TITLE,
) -> str:
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    cells.append(
        f'<mxCell id="title" value={quoteattr(title)} style="text;html=1;fontSize=14" '
        'vertex="1" parent="1"><mxGeometry x="10" y="10" width="600" height="30" as="geometry"/>'
        "</mxCell>"
    )
    for cid, kind, x, y, w, h in containers:
        cells.append(
            f"<mxCell id={quoteattr(cid)} value={quoteattr(cid)} "
            f'style={quoteattr(CONTAINERS[kind]["style"])} vertex="1" parent="1">'
            f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>'
        )
    for nid, label, role, x, y in nodes:
        style = str(resolve_icon(role, "aws")["style_string"])
        cells.append(
            f"<mxCell id={quoteattr(nid)} value={quoteattr(label)} style={quoteattr(style)} "
            f'vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="78" height="78" '
            'as="geometry"/></mxCell>'
        )
    for eid, src, dst, label in edges or []:
        cells.append(
            f"<mxCell id={quoteattr(eid)} value={quoteattr(label)} "
            'style="edgeStyle=orthogonalEdgeStyle;endArrow=open" edge="1" parent="1" '
            f"source={quoteattr(src)} target={quoteattr(dst)}>"
            '<mxGeometry relative="1" as="geometry"/></mxCell>'
        )
    if flow is not None:
        text = "Flow\n" + "\n".join(flow)
        cells.append(
            f'<mxCell id="flow" value={quoteattr(text)} style="text;html=0;whiteSpace=wrap" '
            'vertex="1" parent="1"><mxGeometry x="1500" y="100" width="300" height="200" '
            'as="geometry"/></mxCell>'
        )
    return (
        '<mxfile><diagram name="p"><mxGraphModel gridSize="10"><root>'
        + "".join(cells)
        + "</root></mxGraphModel></diagram></mxfile>"
    )


def hits(tmp_path: Path, xml: str, rule: str) -> list[dict]:
    path = tmp_path / "d.drawio"
    path.write_text(xml, encoding="utf-8")
    (art,) = parse_artifacts(str(path))
    return [f for f in lint(art)["findings"] if f["rule"] == rule]


# Region frame with two AZ frames side by side.
FRAMES: list[Container] = [
    ("vpc", "network_boundary", 40, 60, 900, 400),
    ("az1", "availability_domain", 60, 100, 400, 340),
    ("az2", "availability_domain", 500, 100, 400, 340),
]


def ha(second_label: str = "ALB az2", second_role: str = "lb") -> str:
    return build(
        [
            ("a1", "ALB az1", "lb", 100, 160),
            ("a2", second_label, second_role, 540, 160),
            ("d1", "RDS primary", "managed_sql", 100, 300),
            ("d2", "RDS standby", "managed_sql", 540, 300),
        ],
        FRAMES,
        [("e1", "a1", "d1", "1"), ("e2", "a2", "d2", "2")],
    )


# --- data ----------------------------------------------------------------------------


def test_tables_name_known_roles_and_leave_databases_out() -> None:
    regional, zonal = service_scope.service_scope()
    assert regional | zonal <= set(ROLES)
    assert not regional & zonal
    assert not {"managed_sql", "cache", "rds_instance", "aurora"} & (regional | zonal)
    groups, rows = service_scope._deny()
    for row in rows:
        assert row.src in groups and row.dst in groups and row.reason
    for g in groups.values():
        assert g.roles <= set(ROLES)


def test_rules_are_warnings() -> None:
    assert RULE_SEVERITIES[RULE_MULTI_AZ_SERVICE_DUPLICATED] is Severity.WARNING
    assert RULE_SEVERITIES[RULE_IMPLAUSIBLE_FLOW] is Severity.WARNING


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("ALB-az1", "ALB az2", True),
        ("Amazon ALB 1a", "ALB 1b", True),
        ("ALB primary", "ALB standby", False),
        ("ALB", "NLB", False),
        ("", "ALB", False),
    ],
)
def test_caption_stem(a: str, b: str, same: bool) -> None:
    sa, sb = service_names.caption_stem(a), service_names.caption_stem(b)
    assert (bool(sa) and sa == sb) is same


# --- multi-az-service-duplicated -------------------------------------------------------


def test_load_balancer_per_az_fires_once(tmp_path: Path) -> None:
    (hit,) = hits(tmp_path, ha(), RULE_MULTI_AZ_SERVICE_DUPLICATED)
    assert hit["offenders"] == ["a1", "a2"]
    assert "multi-az-duplicated:alb" in hit["reason"]


def test_negative_primary_and_standby_database_is_legal(tmp_path: Path) -> None:
    xml = ha(second_label="NLB other", second_role="lb")
    assert hits(tmp_path, xml, RULE_MULTI_AZ_SERVICE_DUPLICATED) == []


def test_negative_one_load_balancer_spanning_both_zones(tmp_path: Path) -> None:
    xml = build(
        [("a", "ALB", "lb", 460, 20), ("d1", "RDS", "managed_sql", 100, 300)],
        FRAMES,
        [("e1", "a", "d1", "1")],
    )
    assert hits(tmp_path, xml, RULE_MULTI_AZ_SERVICE_DUPLICATED) == []


def test_negative_two_regions_are_not_one_parent(tmp_path: Path) -> None:
    frames: list[Container] = [
        ("vpc-a", "network_boundary", 40, 60, 450, 400),
        ("vpc-b", "network_boundary", 520, 60, 450, 400),
        ("az-a", "availability_domain", 60, 100, 400, 340),
        ("az-b", "availability_domain", 540, 100, 400, 340),
    ]
    xml = build(
        [("a1", "ALB", "lb", 100, 160), ("a2", "ALB", "lb", 580, 160)],
        frames,
        [("e1", "a1", "a2", "1")],
    )
    assert hits(tmp_path, xml, RULE_MULTI_AZ_SERVICE_DUPLICATED) == []


def test_zonal_outside_az_fires_once(tmp_path: Path) -> None:
    xml = build(
        [("n", "EC2 web", "ec2_instance", 100, 10), ("v", "EC2 app", "ec2_instance", 120, 360)],
        FRAMES,
        [("e1", "n", "v", "1")],
    )
    (hit,) = hits(tmp_path, xml, RULE_MULTI_AZ_SERVICE_DUPLICATED)
    assert "zonal-outside-az" in hit["reason"]
    assert hit["offenders"] == ["n"]


def test_zonal_outside_az_silent_without_az_frames(tmp_path: Path) -> None:
    xml = build(
        [("n", "EC2", "ec2_instance", 100, 160)],
        [("vpc", "network_boundary", 40, 60, 900, 400)],
    )
    assert hits(tmp_path, xml, RULE_MULTI_AZ_SERVICE_DUPLICATED) == []


def test_zonal_inside_az_is_fine(tmp_path: Path) -> None:
    xml = build([("n", "EC2", "ec2_instance", 100, 160)], FRAMES)
    assert hits(tmp_path, xml, RULE_MULTI_AZ_SERVICE_DUPLICATED) == []


def test_c4_is_silent(tmp_path: Path) -> None:
    from rule_engine import linter

    path = tmp_path / "d.drawio"
    path.write_text(ha(), encoding="utf-8")
    (art,) = parse_artifacts(str(path))
    art.diagram_type = "c4-container"
    assert linter._check_multi_az_service_duplicated(art) is False


# --- implausible-flow ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("src", "dst", "pair"),
    [
        (("ALB", "lb"), ("Orders DB", "managed_sql"), "load_balancer->managed_sql"),
        (("DNS", "dns"), ("Orders DB", "managed_sql"), "dns->managed_sql"),
    ],
)
def test_deny_row_fires_once(tmp_path: Path, src, dst, pair) -> None:
    xml = build(
        [("s", src[0], src[1], 100, 100), ("t", dst[0], dst[1], 400, 100)],
        [],
        [("e1", "s", "t", "1")],
    )
    (hit,) = hits(tmp_path, xml, RULE_IMPLAUSIBLE_FLOW)
    assert hit["offenders"] == ["e1"]
    assert f"implausible-flow:{pair}" in hit["reason"]


def test_iac_to_load_balancer_needs_an_operational_label(tmp_path: Path) -> None:
    def xml(label: str) -> str:
        return build(
            [("s", "CloudFormation", "application", 100, 100), ("t", "ALB", "lb", 400, 100)],
            [],
            [("e1", "s", "t", label)],
        )

    assert hits(tmp_path, xml("provisions"), RULE_IMPLAUSIBLE_FLOW) == []
    (hit,) = hits(tmp_path, xml("routes traffic"), RULE_IMPLAUSIBLE_FLOW)
    assert "iac->load_balancer" in hit["reason"]


def test_alb_access_logs_to_a_bucket_is_legal(tmp_path: Path) -> None:
    xml = build(
        [("s", "ALB", "lb", 100, 100), ("t", "access logs", "object_store", 400, 100)],
        [],
        [("e1", "s", "t", "1")],
    )
    assert hits(tmp_path, xml, RULE_IMPLAUSIBLE_FLOW) == []


def test_regional_nat_gateway_outside_az_frames_is_legal(tmp_path: Path) -> None:
    xml = build([("n", "NAT regional", "nat_gateway", 100, 10)], FRAMES)
    assert hits(tmp_path, xml, RULE_MULTI_AZ_SERVICE_DUPLICATED) == []


def test_legal_flows_and_unresolved_roles_are_silent(tmp_path: Path) -> None:
    xml = build(
        [
            ("s", "ALB", "lb", 100, 100),
            ("t", "Orders API", "application", 400, 100),
            ("u", "Orders DB", "managed_sql", 700, 100),
            ("x", "ALB", "lb", 100, 300),
            ("y", "Mystery", "application", 400, 300),
        ],
        [],
        [("e1", "s", "t", "1"), ("e2", "t", "u", "2"), ("e3", "x", "y", "3")],
    )
    assert hits(tmp_path, xml, RULE_IMPLAUSIBLE_FLOW) == []


def test_numeric_marker_reads_the_flow_step(tmp_path: Path) -> None:
    xml = build(
        [("s", "CloudFormation", "application", 100, 100), ("t", "ALB", "lb", 400, 100)],
        [],
        [("e1", "s", "t", "1")],
        flow=["1. CloudFormation routes traffic to the ALB"],
    )
    assert len(hits(tmp_path, xml, RULE_IMPLAUSIBLE_FLOW)) == 1
