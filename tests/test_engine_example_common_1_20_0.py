"""FB-FDE-7 / FB-FDE-11: ``engine_example_common.build()`` forwards node scope,
external, role and band groups to ``build_diagram``."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts"))

from engine_example_common import ExampleSkin, band_groups_of, build  # noqa: E402
from rule_engine.diagram_layout import image_icon  # noqa: E402
from rule_engine.layout.model import ContainerSpec, DiagramSpec, EdgeSpec, NodeSpec  # noqa: E402

_ICON = "img/lib/azure2/general/Resource_Groups.svg"
_ACCT_STYLE = "rounded=0;dashed=1;fillColor=none;strokeColor=#333333;fontColor=#333333;"
_GROUP_STYLE = "rounded=0;dashed=1;fillColor=none;strokeColor=#0078D4;fontColor=#005A9E;"


def _skin(*, with_groups: bool = True) -> ExampleSkin:
    nodes = (
        NodeSpec("user", "user", "actors", "", 0, external=True),
        NodeSpec("fn", "serverless_fn", "workers", "a", 0, container="vpc-a", scope="network"),
        NodeSpec("kb", "llm_platform", "data", "a", 0),
        NodeSpec("gr", "llm_platform", "data", "a", 1),
    )
    edges = (EdgeSpec("e1", "user", "fn", "1"), EdgeSpec("e2", "fn", "kb", "2"))
    containers = (
        ContainerSpec(id="acct", kind="account", region="", parent=None, label_key="a"),
        ContainerSpec(id="vpc-a", kind="vpc", region="a", parent="acct", label_key="v"),
    )
    groups = (("Knowledge", ("kb", "gr")),) if with_groups else ()
    spec = DiagramSpec(
        "ecc",
        "ecc",
        "north-south",
        nodes,
        edges,
        containers,
        ("Flow", "1. in", "2. out"),
        "ecc",
        order="manual",
        band_groups=groups,
        band_group_styles=(("Knowledge", _GROUP_STYLE),) if with_groups else (),
    )
    ids = [n.id for n in nodes]
    return ExampleSkin(
        spec=spec,
        renderers={i: image_icon(_ICON) for i in ids},
        labels={i: i for i in ids},
        container_labels={"acct": "Account", "vpc-a": "VPC"},
        container_styles={"acct": _ACCT_STYLE, "vpc-a": _ACCT_STYLE},
        flow_lines=("Flow", "1. in", "2. out"),
        title="azure ecc — acct / r | 2026-12-09 | v1",
        diagram_id="ecc",
    )


def test_scope_and_external_tokens_are_written() -> None:
    xml = build(_skin())
    user = next(ln for ln in xml.splitlines() if 'id="user"' in ln)
    fn = next(ln for ln in xml.splitlines() if 'id="fn"' in ln)
    assert "external=1" in user
    assert "scope=network" in fn
    assert "external=1" not in fn


def test_band_group_box_is_drawn_with_its_style() -> None:
    xml = build(_skin())
    box = next(ln for ln in xml.splitlines() if 'id="bandgroup-0"' in ln)
    assert 'value="Knowledge"' in box
    assert _GROUP_STYLE in box


def test_no_band_groups_is_byte_inert() -> None:
    assert "bandgroup-" not in build(_skin(with_groups=False))


def test_band_group_caption_override() -> None:
    spec = _skin().spec
    import dataclasses

    spec = dataclasses.replace(spec, band_group_captions=(("Knowledge", "Knowledge base"),))
    assert band_groups_of(spec) == [("Knowledge base", ("kb", "gr"))]


def test_role_scope_and_external_reach_build_diagram(monkeypatch) -> None:
    import engine_example_common as common

    seen = {}
    real = common.build_diagram

    def spy(**kw):
        seen["nodes"] = {n.id: n for n in kw["nodes"]}
        return real(**kw)

    monkeypatch.setattr(common, "build_diagram", spy)
    build(_skin())
    nodes = seen["nodes"]
    assert nodes["user"].external is True and nodes["fn"].external is False
    assert nodes["fn"].scope == "network" and nodes["user"].scope is None
    assert nodes["kb"].role == "llm_platform" and nodes["user"].role == "user"
