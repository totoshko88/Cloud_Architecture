"""1.25.0: ``direct_connect`` is a drawable role (a plain node, no new container kind).

Needs no icon packs: ``direct_connect`` resolves through ``mappings/roles.yaml`` and the
committed icon index. Pins the vocabularies together, the lane, the edge out to the
``on-premises`` lane and reconcile behaviour.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine import draw_cli as dc
from rule_engine import geometry as geo
from rule_engine import reconcile
from rule_engine.constants import DRAW_ROLES, EXTENDED_RESOURCE_TYPES
from rule_engine.diagram_layout import build_diagram, legend_lines_for
from rule_engine.draw import LANE_OF, lane_of
from rule_engine.drawio_model import parse_drawio
from rule_engine.icon_resolver import resolve_icon
from rule_engine.layout.base import ROLE_SCOPE
from rule_engine.layout.model import ContainerSpec, DiagramSpec, EdgeSpec, NodeSpec
from rule_engine.layout_engine import layout
from rule_engine.schema import resource_errors

ROOT = Path(__file__).resolve().parents[1]
ROLES = yaml.safe_load((ROOT / "mappings" / "roles.yaml").read_text(encoding="utf-8"))["roles"]
INDEX = json.loads((ROOT / "mappings" / "icon-index.json").read_text(encoding="utf-8"))
SCHEMA = json.loads((ROOT / "schemas" / "inventory.schema.json").read_text(encoding="utf-8"))
SERVICE_SCOPE = (ROOT / "profiles" / "service-scope.yaml").read_text(encoding="utf-8")

ROUTING_RULES = {
    "edge-direction", "edge-float", "edge-crosses-container", "edge-routing",
    "edge-escapes-container",
}  # fmt: skip


def _resource(kind: str, rid: str | None = None) -> dict[str, object]:
    return {
        "provider": "aws", "resource_type": kind, "native_type": "x", "id": rid or kind,
        "name": rid or kind, "boundary": "acct", "region": "r", "tags": {},
        "config_digest": "0" * 64,
    }  # fmt: skip


def _schema_enum() -> list[str]:
    for branch in SCHEMA["properties"]["resource_type"]["anyOf"]:
        if "enum" in branch:
            return list(branch["enum"])
    raise AssertionError("no enum branch")


def test_direct_connect_is_known_to_every_vocabulary() -> None:
    assert "direct_connect" in EXTENDED_RESOURCE_TYPES and "direct_connect" in DRAW_ROLES
    assert "direct_connect" in _schema_enum()
    assert resource_errors(_resource("direct_connect")) == []
    assert lane_of("direct_connect") == LANE_OF["direct_connect"] == "router"
    assert ROLE_SCOPE["direct_connect"] == "network"
    assert reconcile.role_of({"resource_type": "direct_connect"}, "aws") == "direct_connect"
    assert "direct_connect" in SERVICE_SCOPE  # judged by scope-placement since the owner decision


def test_schema_enum_equals_draw_roles() -> None:
    assert set(_schema_enum()) == set(DRAW_ROLES)


@pytest.mark.parametrize("provider", ["aws", "azure", "gcp", "oci"])
def test_direct_connect_resolves_an_icon_on_every_provider(provider: str) -> None:
    assert resolve_icon("direct_connect", provider)["style_string"]
    assert INDEX["roles"]["direct_connect"][provider]["ref"]


def _spec(with_dx_edge_back: bool = False) -> DiagramSpec:
    edges = [
        EdgeSpec(id="e1", source="dx", target="app", marker="1"),
        EdgeSpec(id="e2", source="dc", target="dx", marker="2")
        if with_dx_edge_back
        else EdgeSpec(id="e2", source="dx", target="dc", marker="2"),
    ]
    return DiagramSpec(
        diagram_id="dx", diagram_name="dx", axis="left-right",
        nodes=(
            NodeSpec(id="dx", role="direct_connect", lane="router", region="r", slot=0,
                     container="vpc"),
            NodeSpec(id="app", role="compute_instance", lane="workers", region="r", slot=0,
                     container="vpc"),
            NodeSpec(id="dc", role="server", lane="on-premises", region="", slot=0,
                     external=True),
        ),
        edges=tuple(edges),
        containers=(
            ContainerSpec(id="acct", kind="account", region="", parent=None,
                          label_key="account"),
            ContainerSpec(id="reg", kind="region", region="r", parent="acct",
                          label_key="region"),
            ContainerSpec(id="vpc", kind="vpc", region="r", parent="reg", label_key="vpc"),
        ),
        flow_lines=("Flow", "1. DX to workload", "2. DX to the data centre"),
        title="aws dx - acct / r | 2026-12-20 | v1",
        node_labels=(("dx", "Direct Connect"), ("app", "App"), ("dc", "Data centre")),
    )  # fmt: skip


def _lint_rules(tmp_path: Path, xml: str, rule: str) -> list[object]:
    import contextlib
    import io

    from rule_engine import cli

    path = tmp_path / "x.drawio"
    path.write_text(xml, encoding="utf-8")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.main(["--file", str(path), "--json"])
    data = json.loads(buf.getvalue())
    art = data[0] if isinstance(data, list) else data
    return [f for f in art["findings"] if f["rule"] == rule]


def _render(spec: DiagramSpec):
    placed = layout(spec)
    renderers = dc._skin_renderers("aws", spec.nodes)
    boundaries = dc._boundaries_from(placed, "aws", {})
    pw, ph = dc._page_size(placed)
    xml = build_diagram(
        diagram_id=spec.diagram_id, diagram_name=spec.diagram_name, title=spec.title,
        boundaries=boundaries, nodes=dc._nodes_from(placed, renderers),
        edges=dc._edges_from(placed), flow_lines=spec.flow_lines,
        legend_lines=legend_lines_for(boundaries), legend_x=placed.legend_x,
        legend_w=placed.legend_w, page_w=pw, page_h=ph,
    )  # fmt: skip
    return placed, xml


def test_direct_connect_sits_in_the_router_lane_inside_the_vpc() -> None:
    placed, _ = _render(_spec())
    assert placed.layout_warnings == () and not placed.degraded
    dx, app, dc_node = placed.nodes["dx"], placed.nodes["app"], placed.nodes["dc"]
    assert dx.x < app.x < dc_node.x  # router before workers before on-premises
    vpc = placed.containers["vpc"]
    assert vpc.x <= dx.x and dx.right <= vpc.right
    assert dc_node.x >= placed.containers["acct"].right  # on-premises stays outside


def test_edge_to_on_premises_raises_no_routing_finding() -> None:
    _, xml = _render(_spec())
    g = geo.build_geometry(parse_drawio(xml, path="<t>.drawio")[0])
    assert geo.check_edge_direction(g) == []
    assert geo.check_edge_crosses_container(g) == []
    assert geo.check_edge_float(g) == []
    errors, warnings = geo.rule_violations(g)
    assert not [v for v in errors + warnings if v[0] in ROUTING_RULES], (errors, warnings)


def test_direct_connect_diagram_has_no_scope_or_direction_lint_finding(tmp_path: Path) -> None:
    _, xml = _render(_spec())
    for rule in ("edge-direction", "edge-crosses-container", "scope-placement", "edge-float"):
        assert _lint_rules(tmp_path, xml, rule) == [], rule


def test_drawing_is_deterministic() -> None:
    assert _render(_spec())[1] == _render(_spec())[1]


@settings(max_examples=25, deadline=None)
@given(slot=st.integers(0, 2), role=st.sampled_from(["direct_connect", "network_firewall"]))
def test_property_router_lane_roles_stay_left_of_workers(slot: int, role: str) -> None:
    spec = _spec()
    nodes = tuple(
        NodeSpec(id="dx", role=role, lane="router", region="r", slot=slot, container="vpc")
        if n.id == "dx" else n
        for n in spec.nodes
    )
    from dataclasses import replace

    placed = layout(replace(spec, nodes=nodes))
    assert placed.nodes["dx"].x < placed.nodes["app"].x


def _empty_diagram(tmp_path: Path) -> Path:
    diagram = tmp_path / "d.drawio"
    diagram.write_text(
        '<mxfile><diagram id="d" name="p"><mxGraphModel><root><mxCell id="0"/>'
        '<mxCell id="1" parent="0"/></root></mxGraphModel></diagram></mxfile>',
        encoding="utf-8",
    )
    return diagram


def test_undrawn_direct_connect_is_a_role_omission_not_an_unknown_type(tmp_path: Path) -> None:
    snap = tmp_path / "inventory-aws-a-r-2026-12-20_0000"
    snap.mkdir()
    (snap / "x.json").write_text(
        json.dumps({"service": "x", "resources": [_resource("direct_connect", "dxcon-1")]}),
        encoding="utf-8",
    )
    report = reconcile.reconcile(snap, _empty_diagram(tmp_path), "aws", coverage_class="landscape")
    assert [o["role"] for o in report.omissions] == ["direct_connect"]


# --- organizations ------------------------------------------------------------------


def test_organizations_is_known_to_every_vocabulary() -> None:
    assert "organizations" in EXTENDED_RESOURCE_TYPES and "organizations" in DRAW_ROLES
    assert "organizations" in _schema_enum()
    assert resource_errors(_resource("organizations")) == []
    assert lane_of("organizations") == LANE_OF["organizations"] == "actors"
    assert ROLE_SCOPE["organizations"] == "global"
    assert reconcile.role_of({"resource_type": "organizations"}, "aws") == "organizations"
    assert "organizations" not in SERVICE_SCOPE
    for role in ("org_root", "org_unit"):  # stay opt-in containers, never node roles
        assert role not in DRAW_ROLES


@pytest.mark.parametrize("provider", ["aws", "azure", "gcp", "oci"])
def test_organizations_resolves_an_icon_on_every_provider(provider: str) -> None:
    assert resolve_icon("organizations", provider)["style_string"]
    assert INDEX["roles"]["organizations"][provider]["ref"]


def _org_spec(external: bool) -> DiagramSpec:
    from dataclasses import replace

    spec = _spec()
    org = NodeSpec(id="org", role="organizations", lane="actors", region="", slot=0,
                   external=external)  # fmt: skip
    return replace(
        spec,
        nodes=(org, *spec.nodes),
        edges=(*spec.edges, EdgeSpec(id="e3", source="org", target="app", marker="3")),
        flow_lines=(*spec.flow_lines, "3. Organization policy applies"),
        node_labels=(*spec.node_labels, ("org", "Organizations")),
    )


@pytest.mark.parametrize("external", [True, False])
def test_organizations_sits_outside_the_account_and_the_vpc(
    external: bool, tmp_path: Path
) -> None:
    placed, xml = _render(_org_spec(external))
    assert placed.layout_warnings == () and not placed.degraded
    org = placed.nodes["org"]
    for cid in ("acct", "vpc"):
        box = placed.containers[cid]
        assert not (box.x <= org.x and org.right <= box.right and box.y <= org.y <= box.bottom)
    assert _lint_rules(tmp_path, xml, "scope-placement") == []
    assert _lint_rules(tmp_path, xml, "geometric-containment") == []


def test_organizations_is_drawn_deterministically() -> None:
    assert _render(_org_spec(True))[1] == _render(_org_spec(True))[1]


def test_organizations_edge_raises_no_routing_finding() -> None:
    _, xml = _render(_org_spec(True))
    g = geo.build_geometry(parse_drawio(xml, path="<t>.drawio")[0])
    assert geo.check_edge_direction(g) == [] and geo.check_edge_float(g) == []
    errors, warnings = geo.rule_violations(g)
    assert not [v for v in errors + warnings if v[0] in ROUTING_RULES], (errors, warnings)


def test_undrawn_organizations_is_an_omission_not_a_waiver(tmp_path: Path) -> None:
    snap = tmp_path / "inventory-aws-a-r-2026-12-20_0001"
    snap.mkdir()
    (snap / "x.json").write_text(
        json.dumps({"service": "x", "resources": [_resource("organizations", "o-1")]}),
        encoding="utf-8",
    )
    report = reconcile.reconcile(snap, _empty_diagram(tmp_path), "aws", coverage_class="landscape")
    assert [o["role"] for o in report.omissions] == ["organizations"]
