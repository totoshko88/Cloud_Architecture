"""1.22.0: styles are escaped once at the writer; container identity survives a
style override; ``container-style-unrecognised`` reports a hidden container."""

from __future__ import annotations

import re

import pytest

from rule_engine import diagram_layout as dl
from rule_engine.cli import parse_artifacts
from rule_engine.constants import is_boundary_container_style
from rule_engine.drawio_model import parse_drawio
from rule_engine.layout.base import SpecError
from rule_engine.linter import lint

_TITLE = "aws t — acct-1 / us-east-1 | 2026-12-12 | v1"
_PATHS = [
    "assets/vendor/gcp-category/Category Icons/Web & Mobile/SVG/WebMobile-512-color.svg",
    "assets/vendor/azure/management + governance/Cost (Classic)/x.svg",
    "assets/vendor/gcp-core/Unique Icons/Café Zürich 日本/SVG/a b.svg",
    "assets/vendor/x/it's <odd>/a.svg",
]


def _build(path: str, label: str, boundaries=(), nodes_extra=()):
    r = dl.image_icon(path)
    nodes = [
        dl.Node(id="a", label=label, x=120, y=150, render=r),
        dl.Node(id="b", label="b & <c>", x=400, y=150, render=r),
        *nodes_extra,
    ]
    return dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=list(boundaries),
        nodes=nodes,
        edges=[dl.Edge(id="e1", source="a", target="b", marker="1")],
        flow_lines=["Flow", "1. a to b"],
        legend_x=800,
        page_w=1300,
        page_h=500,
    )


@pytest.mark.parametrize("path", _PATHS)
def test_special_characters_round_trip(path):
    text = _build(path, 'A & "B" é')
    page = parse_drawio(text, path="t.drawio")[0]
    styles = [c.style for c in page.cells.values() if c.vertex and c.id in ("a", "b")]
    assert len(styles) == 2
    # The path survives verbatim in iconRef when the asset is absent: the
    # style keeps image=<path>, parsed back unescaped.
    assert all(path in s for s in styles)
    assert page.cells["a"].label == 'A & "B" é'


@pytest.mark.parametrize("path", _PATHS[:2])
def test_artifact_parses_and_lints(tmp_path, path):
    f = tmp_path / "t.drawio"
    f.write_text(_build(path, "A & B"), encoding="utf-8")
    rules = {x["rule"] for a in parse_artifacts(str(f)) for x in lint(a)["findings"]}
    assert "parse-error" not in rules


def test_style_attr_is_idempotent_and_inert_on_clean_text():
    clean = "rounded=0;html=1;strokeColor=#00A4A6"
    assert dl._style_attr(clean) == clean
    once = dl._style_attr("a=Web & Mobile")
    assert once == "a=Web &amp; Mobile"
    assert dl._style_attr(once) == once
    assert dl._style_attr("x=&#10;<>") == "x=&#10;&lt;&gt;"


def test_semicolon_in_icon_path_is_rejected():
    with pytest.raises(SpecError, match="';'"):
        dl.image_icon("assets/vendor/a;b/c.svg")


def _az(style: str, **kw):
    return dl.Boundary(id="az-1", label="az", x=60, y=60, w=700, h=300, style=style, **kw)


_RECOLOURED = (
    "rounded=0;whiteSpace=wrap;html=1;dashed=1;fillColor=#FFF2E6;"
    "strokeColor=#147EBA;verticalAlign=top"
)


def test_recoloured_container_gets_kind_token_from_presentation_kind():
    assert not is_boundary_container_style("az-1", _RECOLOURED)
    text = _build(_PATHS[0], "x", boundaries=[_az(_RECOLOURED, kind="az")])
    page = parse_drawio(text, path="t.drawio")[0]
    style = page.cells["az-1"].style
    assert "kind=availability_domain" in style
    assert is_boundary_container_style("az-1", style)


def test_default_style_is_byte_identical_and_untagged():
    default = (
        "rounded=0;whiteSpace=wrap;html=1;dashed=1;fillColor=none;"
        "strokeColor=#00A4A6;verticalAlign=top"
    )
    text = _build(_PATHS[0], "x", boundaries=[_az(default, kind="az")])
    assert "kind=" not in re.search(r'id="az-1"[^>]*style="([^"]*)"', text).group(1)


def test_unrecognised_container_with_children_is_an_error(tmp_path):
    text = _build(_PATHS[0], "x", boundaries=[_az(_RECOLOURED)])  # no kind: hidden
    # Parent a node to the box, as a hand-authored file would.
    text = re.sub(r'(<mxCell id="a"[^>]*?)parent="1"', r'\1parent="az-1"', text, count=1)
    f = tmp_path / "t.drawio"
    f.write_text(text, encoding="utf-8")
    arts = parse_artifacts(str(f))
    assert [list(a.unrecognised_containers or ()) for a in arts] == [["az-1"]]
    found = {x["rule"]: x["severity"] for a in arts for x in lint(a)["findings"]}
    assert found["container-style-unrecognised"] == "ERROR"


def test_recognised_container_is_not_reported(tmp_path):
    text = _build(_PATHS[0], "x", boundaries=[_az(_RECOLOURED, kind="az")])
    text = re.sub(r'(<mxCell id="a"[^>]*?)parent="1"', r'\1parent="az-1"', text, count=1)
    f = tmp_path / "t.drawio"
    f.write_text(text, encoding="utf-8")
    rules = {x["rule"] for a in parse_artifacts(str(f)) for x in lint(a)["findings"]}
    assert "container-style-unrecognised" not in rules


def test_parent_cycle_is_not_reported_as_unrecognised_container(tmp_path):
    cell = (
        '<mxCell id="{i}" value="{v}" style="rounded=0;" vertex="1" parent="{p}">'
        '<mxGeometry x="40" y="40" width="78" height="78" as="geometry"/></mxCell>'
    )
    xml = (
        '<mxfile><diagram name="c" id="c"><mxGraphModel gridSize="10"><root>'
        '<mxCell id="0"/><mxCell id="1" parent="0"/>'
        + cell.format(i="alpha", v="Alpha", p="beta")
        + cell.format(i="beta", v="Beta", p="alpha")
        + "</root></mxGraphModel></diagram></mxfile>"
    )
    f = tmp_path / "cycle.drawio"
    f.write_text(xml, encoding="utf-8")
    rules = {x["rule"] for a in parse_artifacts(str(f)) for x in lint(a)["findings"]}
    assert "container-style-unrecognised" not in rules
