"""1.22.0 grouping container kinds: ASG, AWS Organizations, Azure groups."""

from __future__ import annotations

import re

import pytest
import yaml

from rule_engine import diagram_layout as dl
from rule_engine.cli import parse_artifacts
from rule_engine.constants import (
    CONTAINER_KINDS,
    CROSS_CUTTING_CONTAINER_KINDS,
    is_boundary_container_style,
    resolve_bundled_dir,
)
from rule_engine.contrast import contrast_ratio, parse_color
from rule_engine.diagram_layout import container_style
from rule_engine.draw_cli import _container_style
from rule_engine.geometry import check_container_overlap, classify_container_kinds
from rule_engine.geometry.model import Box, DiagramGeometry
from rule_engine.linter import lint

_NEW = {
    "aws": ("auto_scaling_group", "org_root", "org_unit"),
    "azure": ("management_group", "resource_group"),
}
_PAIRS = [(p, k) for p, ks in _NEW.items() for k in ks]


def _containers(provider: str) -> dict:
    path = resolve_bundled_dir("mappings") / f"{provider}-icons.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["containers"]


def _tokens(style: str) -> dict[str, str]:
    return dict(t.split("=", 1) for t in style.split(";") if "=" in t)


@pytest.mark.parametrize(("provider", "kind"), _PAIRS)
def test_kind_is_declared_and_known(provider: str, kind: str) -> None:
    assert kind in CONTAINER_KINDS
    assert kind in _containers(provider)


@pytest.mark.parametrize(("provider", "kind"), _PAIRS)
def test_builder_style_is_a_container_and_classifies_to_its_kind(provider, kind) -> None:
    style = container_style(kind, provider)
    assert f"kind={kind}" in style
    assert is_boundary_container_style("any-id", style)
    maps = {provider: _containers(provider)}
    assert classify_container_kinds(style, [provider], maps) == {kind}


@pytest.mark.parametrize(("provider", "kind"), _PAIRS)
def test_signature_alone_recognises_the_kind(provider, kind) -> None:
    style = _containers(provider)[kind]["style"]
    maps = {provider: _containers(provider)}
    assert kind in classify_container_kinds(style, [provider], maps)


@pytest.mark.parametrize(("provider", "kind"), _PAIRS)
def test_caption_contrast_on_white(provider, kind) -> None:
    tok = _tokens(_containers(provider)[kind]["style"])
    assert contrast_ratio(parse_color(tok["fontColor"]), parse_color("#FFFFFF")) >= 4.5


@pytest.mark.parametrize(("provider", "kind"), _PAIRS)
def test_draw_cli_resolves_the_kind(provider, kind) -> None:
    assert f"kind={kind}" in _container_style(kind, provider)


def test_draw_cli_falls_back_to_boundary_when_undeclared() -> None:
    # gcp declares none of the grouping kinds: the account-level style is used.
    assert _container_style("org_unit", "gcp") == _container_style("account", "gcp")


def _geo(styles: dict[str, str]) -> DiagramGeometry:
    geo = DiagramGeometry()
    geo.containers["az-a"] = Box("az-a", 0, 0, 200, 300)
    geo.containers["az-b"] = Box("az-b", 240, 0, 200, 300)
    geo.containers["asg"] = Box("asg", 100, 50, 240, 100)  # spans both AZ boxes
    geo.container_styles.update(styles)
    return geo


def test_auto_scaling_group_may_span_az_boxes() -> None:
    assert "auto_scaling_group" in CROSS_CUTTING_CONTAINER_KINDS
    geo = _geo({"asg": container_style("auto_scaling_group", "aws")})
    assert check_container_overlap(geo) == []


def test_other_kinds_still_overlap() -> None:
    geo = _geo({"asg": container_style("org_unit", "aws")})
    assert check_container_overlap(geo) == [("asg", "az-a"), ("asg", "az-b")]


def test_unmarked_box_still_overlaps() -> None:
    assert check_container_overlap(_geo({})) == [("asg", "az-a"), ("asg", "az-b")]


@pytest.mark.parametrize(("provider", "kind"), _PAIRS)
def test_built_diagram_lints_without_container_findings(tmp_path, provider, kind) -> None:
    r = dl.image_icon("assets/vendor/x/a.svg")
    box = dl.Boundary(
        id="grp-1",
        label="group",
        x=60,
        y=60,
        w=700,
        h=300,
        style=container_style(kind, provider, with_kind_token=False),
        container_kind=kind,
    )
    text = dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=f"{provider} t \u2014 acct-1 / r | 2026-12-14 | v1",
        boundaries=[box],
        nodes=[dl.Node(id="a", label="a", x=120, y=150, render=r)],
        edges=[],
        flow_lines=["Flow"],
        legend_x=800,
        page_w=1300,
        page_h=500,
    )
    text = re.sub(r'(<mxCell id="a"[^>]*?)parent="1"', r'\1parent="grp-1"', text, count=1)
    f = tmp_path / "t.drawio"
    f.write_text(text, encoding="utf-8")
    rules = {x["rule"] for a in parse_artifacts(str(f)) for x in lint(a)["findings"]}
    assert not rules & {"container-style-unrecognised", "container-style", "parse-error"}
