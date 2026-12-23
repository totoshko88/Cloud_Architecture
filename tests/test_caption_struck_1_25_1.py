"""1.25.1: a band group no longer strikes its region caption, and
``container-caption-struck`` reports the defect.

No icon assets are needed: nodes use the fake Azure icon path of
``test_engine_example_common_1_20_0`` (the path is only written, never read).
"""

from __future__ import annotations

import os
import sys

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts"))

from engine_example_common import ExampleSkin, build  # noqa: E402
from rule_engine import geometry as geo  # noqa: E402
from rule_engine.diagram_layout import image_icon  # noqa: E402
from rule_engine.drawio_model import parse_drawio  # noqa: E402
from rule_engine.layout.model import ContainerSpec, DiagramSpec, EdgeSpec, NodeSpec  # noqa: E402

_ICON = "img/lib/azure2/general/Resource_Groups.svg"
_BOX = (
    "rounded=0;whiteSpace=wrap;html=1;dashed=1;fillColor=none;verticalAlign=top;"
    "align=left;spacingLeft=10;fontSize=12;strokeColor=#333333;fontColor=#333333;"
)
#: A dashed borderless group parses as a Boundary container; a solid one as a
#: decorative group box. Both shapes must be judged.
_GROUPS = (
    "rounded=0;dashed=1;fillColor=none;strokeColor=#0078D4;fontColor=#005A9E;",
    "rounded=1;fillColor=#FFFFFF;strokeColor=#0078D4;fontColor=#005A9E;",
)
_GROUP = _GROUPS[0]
_TITLE = "azure ecc — acct / r | 2026-12-09 | v1"
_REGION_CAPTION = "Region eu-central-1 with a long caption"


def _skin(n: int = 2, caption: str = "Knowledge", group: str = _GROUP) -> ExampleSkin:
    """account ⊃ region; the region's first child is a band group."""
    ids = [f"m{i}" for i in range(n)]
    nodes = tuple(
        NodeSpec(i, "llm_platform", "data", "a", k, container="region-a", scope="regional")
        for k, i in enumerate(ids)
    )
    containers = (
        ContainerSpec(id="acct", kind="account", region="", parent=None, label_key="a"),
        ContainerSpec(id="region-a", kind="region", region="a", parent="acct", label_key="r"),
    )
    spec = DiagramSpec(
        "ecc",
        "ecc",
        "north-south",
        nodes,
        (EdgeSpec("e1", ids[0], ids[-1], "1"),) if n > 1 else (),
        containers,
        ("Flow", "1. in"),
        "ecc",
        band_groups=((caption, tuple(ids)),),
        band_group_styles=((caption, group),),
    )
    return ExampleSkin(
        spec=spec,
        renderers={i: image_icon(_ICON) for i in ids},
        labels={i: i for i in ids},
        container_labels={"acct": "Account", "region-a": _REGION_CAPTION},
        container_styles={"acct": _BOX, "region-a": _BOX},
        flow_lines=("Flow", "1. in"),
        title=_TITLE,
        diagram_id="ecc",
    )


def _geo(xml: str) -> geo.DiagramGeometry:
    return geo.build_geometry(parse_drawio(xml, path="t.drawio")[0])


def _group_box(g: geo.DiagramGeometry) -> geo.Box:
    return g.group_boxes.get("bandgroup-0") or g.containers["bandgroup-0"]


def _set_group_box(g: geo.DiagramGeometry, box: geo.Box) -> None:
    target = g.group_boxes if "bandgroup-0" in g.group_boxes else g.containers
    target["bandgroup-0"] = box


@pytest.mark.parametrize("style", _GROUPS)
def test_band_group_border_clears_region_caption(style: str) -> None:
    g = _geo(build(_skin(group=style)))
    region, group = g.containers["boundary-region-a"], _group_box(g)
    # The 12px strike: the group top used to sit 12px under the region top.
    assert group.y >= region.y + 30 + 10
    assert geo.check_container_caption_struck(g) == []


def test_rule_positive_on_a_hand_placed_strike() -> None:
    g = _geo(build(_skin()))
    region = g.containers["boundary-region-a"]
    _set_group_box(g, geo.Box("bandgroup-0", region.x + 20, region.y + 12, 400, 120))
    assert ("bandgroup-0", "boundary-region-a") in geo.check_container_caption_struck(g)


def test_rule_negative_border_on_caption_edge_or_below() -> None:
    g = _geo(build(_skin()))
    region = g.containers["boundary-region-a"]
    for dy in (30, 40):  # on the caption's bottom edge, below it
        _set_group_box(g, geo.Box("bandgroup-0", region.x + 20, region.y + dy, 400, 120))
        assert geo.check_container_caption_struck(g) == [], dy


def test_lint_reports_it_as_warning() -> None:
    from rule_engine.linter import RULE_CONTAINER_CAPTION_STRUCK, RULES, Severity

    specs = {r.name: r for r, _fn in RULES}
    assert RULE_CONTAINER_CAPTION_STRUCK == "container-caption-struck"
    assert specs[RULE_CONTAINER_CAPTION_STRUCK].default is Severity.WARNING
    assert specs[RULE_CONTAINER_CAPTION_STRUCK].landscape is None


def test_two_runs_are_identical() -> None:
    assert build(_skin()) == build(_skin())


def test_no_band_groups_is_unchanged_by_the_pad() -> None:
    from rule_engine.layout.place import _band_group_top_pad

    assert _band_group_top_pad("region-a", {}, {}, (), 0) == 0


@settings(max_examples=40, deadline=None)
@given(
    n=st.integers(1, 4),
    caption=st.text("abcdefgh ", min_size=1, max_size=60).map(str.strip).filter(bool),
)
def test_band_group_never_strikes_its_region(n: int, caption: str) -> None:
    g = _geo(build(_skin(n, caption, _GROUPS[1])))
    assert geo.check_container_caption_struck(g) == []
