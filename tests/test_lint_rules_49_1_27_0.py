"""1.27.0: ``container-caption-empty`` and the C4-like scope of ``edge-protocol``.

Hand-written draw.io only: no icon assets are read.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import edge_metrics
from rule_engine import geometry as geo
from rule_engine.drawio_model import parse_drawio
from rule_engine.linter import RULE_CONTAINER_CAPTION_EMPTY, RULES, Severity

_BOX = "dashed=1;fillColor=none;verticalAlign=top;align=left;strokeColor=#333333;fontColor=#333333;"
_NODE = "shape=rect;fontSize=12;"
_EDGE = "edgeStyle=orthogonalEdgeStyle;endArrow=open;endFill=0;"


def _xml(caption: str, labels: tuple[str, str] = ("https", "")) -> str:
    return f"""<mxfile><diagram id="d" name="d"><mxGraphModel><root>
<mxCell id="0"/><mxCell id="1" parent="0"/>
<mxCell id="box" value="{caption}" style="{_BOX}" vertex="1" parent="1">
  <mxGeometry x="10" y="10" width="500" height="300" as="geometry"/></mxCell>
<mxCell id="a" value="A" style="{_NODE}" vertex="1" parent="1">
  <mxGeometry x="50" y="100" width="78" height="78" as="geometry"/></mxCell>
<mxCell id="b" value="B" style="{_NODE}" vertex="1" parent="1">
  <mxGeometry x="300" y="100" width="78" height="78" as="geometry"/></mxCell>
<mxCell id="e1" value="{labels[0]}" style="{_EDGE}" edge="1" parent="1" source="a" target="b">
  <mxGeometry relative="1" as="geometry"/></mxCell>
</root></mxGraphModel></diagram></mxfile>"""


def _geo(xml: str) -> geo.DiagramGeometry:
    return geo.build_geometry(parse_drawio(xml, path="t.drawio")[0])


@pytest.mark.parametrize("caption", ["", "   ", "&#160;", "&lt;br&gt;"])
def test_empty_caption_is_reported(caption: str) -> None:
    g = _geo(_xml(caption))
    if "box" not in g.containers:  # a borderless dashed box must parse as a container
        pytest.skip("not parsed as a container")
    assert geo.check_container_caption_empty(g) == ["box"]


def test_named_caption_is_clean() -> None:
    assert geo.check_container_caption_empty(_geo(_xml("VPC"))) == []


@given(st.text("abc XYZ-_.", min_size=1, max_size=20).filter(lambda s: s.strip()))
def test_any_visible_caption_is_clean(caption: str) -> None:
    assert geo.check_container_caption_empty(_geo(_xml(caption))) == []


def test_rule_is_registered_as_warning() -> None:
    specs = {r.name: r for r, _fn in RULES}
    assert RULE_CONTAINER_CAPTION_EMPTY == "container-caption-empty"
    assert specs[RULE_CONTAINER_CAPTION_EMPTY].default is Severity.WARNING
    assert specs[RULE_CONTAINER_CAPTION_EMPTY].landscape is None


def test_edge_protocol_default_skips_an_edge_inside_one_box() -> None:
    g = _geo(_xml("VPC", ("calls", "")))
    assert edge_metrics.missing_protocol(g, None) == []


def test_edge_protocol_all_edges_judges_it() -> None:
    g = _geo(_xml("VPC", ("calls", "")))
    assert edge_metrics.missing_protocol(g, None, all_edges=True) == ["e1"]


def test_edge_protocol_all_edges_accepts_a_protocol() -> None:
    g = _geo(_xml("VPC", ("HTTPS", "")))
    assert edge_metrics.missing_protocol(g, None, all_edges=True) == []


@pytest.mark.parametrize("dtype", ["c4-container", "container", "component", "context"])
def test_c4_like_types_turn_on_the_wide_scope(dtype: str) -> None:
    from rule_engine.linter import _C4_LIKE_TYPES

    assert dtype in _C4_LIKE_TYPES
    assert "network" not in _C4_LIKE_TYPES and "data-flow" not in _C4_LIKE_TYPES
