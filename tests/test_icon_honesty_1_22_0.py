"""1.22.0 PR7 part 1: icon honesty (FB-69, FB-71, FB-74/76/79/81/86/89/108).

Covers the advisory ``icon-honesty`` warning, the ``assets/icons/`` existence check, and the
neutral roles, which must agree across every role vocabulary.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from rule_engine import icon_refs
from rule_engine.constants import DRAW_ROLES
from rule_engine.diagram_layout import image_icon
from rule_engine.draw import lane_of
from rule_engine.icon_refs import IconRef, honesty_findings
from rule_engine.icon_resolver import resolve_icon
from rule_engine.layout.base import ROLE_SCOPE, SpecError
from rule_engine.linter import Artifact, _check_icon_honesty
from rule_engine.schema import resource_errors
from rule_engine.verify_icon import verify_drawio

ROOT = Path(__file__).resolve().parents[1]
ROLES = yaml.safe_load((ROOT / "mappings" / "roles.yaml").read_text(encoding="utf-8"))["roles"]
AWS = yaml.safe_load((ROOT / "mappings" / "aws-icons.yaml").read_text(encoding="utf-8"))[
    "resources"
]
GENERIC = yaml.safe_load((ROOT / "mappings" / "generic-icons.yaml").read_text(encoding="utf-8"))[
    "resources"
]
K8S = yaml.safe_load((ROOT / "mappings" / "kubernetes-icons.yaml").read_text(encoding="utf-8"))[
    "resources"
]
STENCILS = set(
    json.loads((ROOT / "mappings" / "drawio-stencils.json").read_text(encoding="utf-8"))["ids"]
)

NEUTRAL_AWS = ("server", "workstation", "application", "state_file")
NEUTRAL_GENERIC = (*NEUTRAL_AWS, "vm", "terminal", "load_balancer")


# --- honesty findings ---------------------------------------------------------------


def _refs(cell: str, kind: str, ref: str) -> dict[str, list[IconRef]]:
    return {cell: [IconRef(cell, kind, ref)]}


def test_generic_shape_in_a_vendor_diagram_is_a_fallback() -> None:
    found = honesty_findings(
        _refs("n1", "generic-shape", "mxgraph.networks.server"),
        {"n1": "Lambda"},
        "aws x — a / r | 2026-12-14 | v1",
    )
    assert [(c, code) for c, code, _ in found] == [("n1", "generic-fallback")]


def test_generic_shape_in_a_generic_or_untitled_diagram_is_fine() -> None:
    refs = _refs("n1", "generic-shape", "mxgraph.networks.server")
    assert not honesty_findings(refs, {"n1": "x"}, "generic x — a / r | 2026-12-14 | v1")
    assert not honesty_findings(refs, {"n1": "x"}, "")


def test_plain_box_and_group_frames_are_not_fallbacks() -> None:
    title = "aws x — a / r | 2026-12-14 | v1"
    assert not honesty_findings(_refs("ext", "generic-shape", "rounded"), {"ext": "Slack"}, title)
    assert not honesty_findings(
        _refs("flowgroup-0", "generic-shape", "mxgraph.networks.server"), {}, title
    )


def test_label_vendor_must_match_icon_vendor() -> None:
    refs = _refs("n1", "azure2", "img/lib/azure2/compute/Function_Apps.svg")
    found = honesty_findings(refs, {"n1": "AWS Lambda"}, "")
    assert [(c, code) for c, code, _ in found] == [("n1", "vendor-mismatch")]
    assert not honesty_findings(refs, {"n1": "Azure Functions"}, "")
    # two vendors named, or none named: not judged
    assert not honesty_findings(refs, {"n1": "AWS to Azure sync"}, "")
    assert not honesty_findings(refs, {"n1": "Functions"}, "")


@pytest.mark.parametrize(
    ("kind", "ref", "vendor"),
    [
        ("resIcon", "mxgraph.aws4.lambda", "aws"),
        ("azure2", "img/lib/azure2/x.svg", "azure"),
        ("oci-slug", "functions", "oci"),
        ("image", "assets/vendor/gcp-core/Unique Icons/A/SVG/a.svg", "gcp"),
        ("image", "assets/vendor/aws-icons/x.svg", "aws"),
        ("image", "assets/icons/mine.svg", None),
        ("generic-shape", "rounded", None),
    ],
)
def test_icon_vendor(kind: str, ref: str, vendor: str | None) -> None:
    assert icon_refs.icon_vendor(IconRef("n", kind, ref)) == vendor


def test_lint_rule_is_a_warning_naming_the_cells() -> None:
    assert _check_icon_honesty(Artifact(kind="diagram", path="d.drawio")) is False
    hit = _check_icon_honesty(
        Artifact(kind="diagram", path="d.drawio", icon_honesty=["n1:generic-fallback"])
    )
    assert hit.offenders == ("n1",)
    assert hit.reason == "generic-fallback"


def _drawio(cells: str) -> str:
    return (
        '<mxfile><diagram id="d" name="p"><mxGraphModel><root><mxCell id="0"/>'
        f'<mxCell id="1" parent="0"/>{cells}</root></mxGraphModel></diagram></mxfile>'
    )


def _node(cid: str, label: str, style: str) -> str:
    return (
        f'<mxCell id="{cid}" value="{label}" style="{style}" vertex="1" parent="1">'
        '<mxGeometry x="0" y="0" width="78" height="78" as="geometry"/></mxCell>'
    )


def test_verify_icon_reports_warnings_without_changing_the_exit_code(tmp_path: Path) -> None:
    (tmp_path / "mappings").mkdir()
    title = (
        '<mxCell id="t" value="aws demo — 1 / r | 2026-12-14 | v1" style="text;html=1;" '
        'vertex="1" parent="1"><mxGeometry x="0" y="0" width="200" height="20" as="geometry"/></mxCell>'
    )
    path = tmp_path / "d.drawio"
    path.write_text(
        _drawio(
            title + _node("n1", "Queue", "shape=mxgraph.networks.server;whiteSpace=wrap;html=1;")
        ),
        encoding="utf-8",
    )
    report = verify_drawio(str(path), str(tmp_path))
    assert [w["code"] for w in report["warnings"]] == ["generic-fallback"]  # type: ignore[index]
    assert report["unresolved"] == 0


# --- project icons (FB-71) -----------------------------------------------------------


def test_project_icon_is_embedded_with_icon_ref(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "assets" / "icons").mkdir(parents=True)
    (tmp_path / "assets" / "icons" / "mine.svg").write_text("<svg/>", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    from rule_engine.diagram_layout import Node

    cell = image_icon("assets/icons/mine.svg")(Node(id="n", label="Mine", x=0, y=0), "1")
    assert "iconRef=assets/icons/mine.svg;" in cell
    assert "image=data:image/svg+xml," in cell


def test_missing_project_icon_is_reported_not_emitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SpecError, match="assets/icons/gone.svg"):
        image_icon("assets/icons/gone.svg")


def test_verify_icon_flags_a_missing_project_icon_file(tmp_path: Path) -> None:
    (tmp_path / "mappings").mkdir()
    (tmp_path / "assets" / "icons").mkdir(parents=True)
    (tmp_path / "assets" / "icons" / "here.svg").write_text("<svg/>", encoding="utf-8")
    style = "image;html=1;aspect=fixed;image=assets/icons/{}.svg"
    path = tmp_path / "d.drawio"
    path.write_text(
        _drawio(_node("ok", "A", style.format("here")) + _node("bad", "B", style.format("gone"))),
        encoding="utf-8",
    )
    report = verify_drawio(str(path), str(tmp_path))
    status = {r["cell_id"]: r["status"] for r in report["references"]}  # type: ignore[attr-defined]
    assert status == {"ok": "resolved", "bad": "unresolved"}


# --- neutral roles -------------------------------------------------------------------


@pytest.mark.parametrize("role", NEUTRAL_AWS)
def test_neutral_role_is_in_every_vocabulary(role: str) -> None:
    assert role in DRAW_ROLES
    assert role in ROLES
    assert role in AWS
    assert lane_of(role)
    assert role not in ROLE_SCOPE  # neutral: never judged against a network boundary
    assert resolve_icon(role, "aws")["style_string"]
    assert (
        resource_errors(
            {
                "provider": "aws",
                "resource_type": role,
                "native_type": "x",
                "id": role,
                "name": role,
                "boundary": "acct",
                "region": "r",
                "tags": {},
                "config_digest": "0" * 64,
            }
        )
        == []
    )


@pytest.mark.parametrize("role", NEUTRAL_GENERIC)
def test_neutral_generic_stencil_exists_in_the_drawio_manifest(role: str) -> None:
    shape = GENERIC[role]["style"].split("shape=", 1)[1].split(";", 1)[0]
    assert shape in STENCILS
    assert resolve_icon(role, "generic")["style_string"]


def test_neutral_aws_glyphs_are_general_pack_files_that_exist_when_the_pack_does() -> None:
    for role in NEUTRAL_AWS:
        style = AWS[role]["style"]
        assert "Res_General-Icons" in style
        rel = style.split("image=", 1)[1]
        pack = ROOT / rel
        if (ROOT / "assets" / "vendor").is_dir():
            assert pack.is_file(), rel


def test_kube_proxy_role_points_at_the_pack_file() -> None:
    style = K8S["k8s_kube_proxy"]["style"]
    assert style.endswith("control_plane_components/labeled/k-proxy.svg")
    assert "container_runtime" not in str(K8S)  # no pack glyph exists; deferred
