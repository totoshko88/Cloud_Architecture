"""1.23.0 icon honesty part 2: pack manifest (FB-54), closest-icon table (FB-55), new roles.

No test needs the icon packs: every path check reads the committed manifests.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
import yaml

from rule_engine.constants import DRAW_ROLES
from rule_engine.draw import lane_of
from rule_engine.icon_closest import (
    STATUS_CLOSEST,
    STATUS_LEGACY,
    closest_entries,
    closest_for_role,
    closest_match,
)
from rule_engine.icon_refs import IconRef, honesty_findings
from rule_engine.icon_resolver import resolve_icon
from rule_engine.layout.base import ROLE_SCOPE
from rule_engine.linter import Artifact, _check_icon_honesty
from rule_engine.pack_manifest import MANIFEST_FILE, build_manifest, manifest_to_json
from rule_engine.schema import resource_errors
from rule_engine.verify_icon import verify_drawio

ROOT = Path(__file__).resolve().parents[1]
MAPPINGS = ROOT / "mappings"


def _yaml(name: str) -> dict:
    return yaml.safe_load((MAPPINGS / name).read_text(encoding="utf-8"))


ROLES = _yaml("roles.yaml")["roles"]
AWS = _yaml("aws-icons.yaml")["resources"]
K8S = _yaml("kubernetes-icons.yaml")["resources"]
AZURE2 = set(json.loads((MAPPINGS / "azure2-shapes.json").read_text(encoding="utf-8"))["paths"])
INDEX = json.loads((MAPPINGS / "icon-index.json").read_text(encoding="utf-8"))


# --- pack manifest (FB-54) -----------------------------------------------------------


def test_committed_manifest_is_current() -> None:
    expected = manifest_to_json(build_manifest(MAPPINGS / "asset-sources.yaml"))
    assert (MAPPINGS / MANIFEST_FILE).read_text(encoding="utf-8") == expected


def test_every_pack_declares_version_release_pin_and_licence() -> None:
    packs = json.loads((MAPPINGS / MANIFEST_FILE).read_text(encoding="utf-8"))["packs"]
    sources = _yaml("asset-sources.yaml")["providers"]
    assert (
        set(packs)
        == set(sources)
        == {
            "aws",
            "azure",
            "gcp_category",
            "gcp_core",
            "kubernetes",
            "oci",
            "opensource",
        }
    )
    for key, pack in packs.items():
        assert pack["version"], key
        assert pack["released"] == "unknown" or len(pack["released"]) == 10, key
        assert len(pack["sha256"]) == 64 and pack["size"] > 0, key
        assert pack["license"] and pack["url"].startswith("https://"), key


def test_manifest_digests_agree_with_the_icon_index() -> None:
    packs = json.loads((MAPPINGS / MANIFEST_FILE).read_text(encoding="utf-8"))["packs"]
    summary = INDEX["pack_summary"]
    for provider in ("aws", "azure", "oci"):
        assert summary[provider]["sha256"] == packs[provider]["sha256"]
    assert summary["gcp"]["sha256"] == packs["gcp_core"]["sha256"]


def test_aws_version_is_the_archive_name() -> None:
    aws = json.loads((MAPPINGS / MANIFEST_FILE).read_text(encoding="utf-8"))["packs"]["aws"]
    assert f"Icon-package_{aws['version']}." in aws["url"]


# --- closest-icon table (FB-55) ------------------------------------------------------


def test_table_rows_are_unique_and_well_formed() -> None:
    entries = closest_entries()
    assert entries
    for e in entries:
        assert e.provider in {"gcp", "azure"}
        assert e.status in {STATUS_CLOSEST, STATUS_LEGACY}
        assert e.services and e.exact and e.icon
    keys = Counter((e.provider, e.role, e.icon, e.exact) for e in entries)
    assert max(keys.values()) == 1


def test_role_rows_name_the_icon_the_mapping_really_draws() -> None:
    for e in closest_entries():
        if not e.role:
            continue
        style = _yaml(f"{e.provider}-icons.yaml")["resources"][e.role]["style"]
        assert e.icon in style, (e.provider, e.role)


def test_azure_stand_ins_exist_in_the_azure2_manifest() -> None:
    for e in closest_entries():
        if e.provider == "azure":
            assert f"img/lib/{e.icon}" in AZURE2, e.icon


def test_gcp_category_roles_are_all_listed() -> None:
    """A gcp role drawn with a category icon is a stand-in unless its service is the category."""
    listed = {e.role for e in closest_entries() if e.provider == "gcp"}
    gcp = _yaml("gcp-icons.yaml")["resources"]
    category = {r for r, v in gcp.items() if v.get("icon_provenance") == "category"}
    # Structural and generic roles draw the category itself or a resource of it.
    structural = {"boundary", "network_boundary", "route_table", "principal", "policy"}
    structural |= {"resource", "dynamodb"}
    assert category - listed <= structural


def test_azure_iam_stays_on_the_legacy_glyph_and_is_marked_legacy() -> None:
    style = _yaml("azure-icons.yaml")["resources"]["iam"]["style"]
    assert "Azure_Active_Directory.svg" in style  # pack V24 has no Entra ID glyph to move to
    (entry,) = closest_for_role("azure", "iam")
    assert entry.status == STATUS_LEGACY


def _azure_ref(path: str) -> dict[str, list[IconRef]]:
    return {"n1": [IconRef("n1", "azure2", f"img/lib/azure2/{path}")]}


def _gcp_ref(name: str) -> dict[str, list[IconRef]]:
    return {
        "n1": [IconRef("n1", "image", f"assets/vendor/gcp-category/Category Icons/X/SVG/{name}")]
    }


def test_closest_is_reported_when_icon_and_label_both_match() -> None:
    found = honesty_findings(_gcp_ref("Networking-512-color-rgb.svg"), {"n1": "Cloud CDN"}, "")
    assert [(c, code) for c, code, _ in found] == [("n1", "closest-icon")]
    assert "Cloud CDN has no icon of its own" in found[0][2]


def test_label_alone_or_icon_alone_is_not_reported() -> None:
    refs = _gcp_ref("Networking-512-color-rgb.svg")
    assert not honesty_findings(refs, {"n1": "VPC network"}, "")
    assert not honesty_findings(_gcp_ref("Storage-512-color.svg"), {"n1": "Cloud CDN"}, "")


def test_label_match_is_by_whole_words() -> None:
    assert closest_match("Networking-512-color-rgb.svg", "Cloud CDN (edge)")
    assert closest_match("Networking-512-color-rgb.svg", "abcdn") is None
    assert closest_match("Networking-512-color-rgb.svg", "cloud-cdn") is not None


def test_legacy_glyph_is_reported_as_legacy() -> None:
    refs = _azure_ref("identity/Azure_Active_Directory.svg")
    found = honesty_findings(refs, {"n1": "Microsoft Entra ID"}, "")
    assert [(c, code) for c, code, _ in found] == [("n1", "legacy-icon")]
    assert "no current icon in the pack" in found[0][2]


def test_standin_for_a_service_without_a_glyph() -> None:
    refs = _azure_ref("management_governance/Recovery_Services_Vaults.svg")
    found = honesty_findings(refs, {"n1": "Azure Site Recovery"}, "")
    assert [code for _, code, _ in found] == ["closest-icon"]
    assert not honesty_findings(refs, {"n1": "Recovery Vault"}, "")


def test_vendor_mismatch_wins_over_closest() -> None:
    found = honesty_findings(
        _gcp_ref("Networking-512-color-rgb.svg"), {"n1": "AWS CloudFront CDN"}, ""
    )
    assert [code for _, code, _ in found] == ["vendor-mismatch"]


def test_lint_rule_stays_a_warning_with_the_new_codes() -> None:
    hit = _check_icon_honesty(
        Artifact(kind="diagram", path="d.drawio", icon_honesty=["a:closest-icon", "b:legacy-icon"])
    )
    assert hit.offenders == ("a", "b")
    assert hit.reason == "closest-icon+legacy-icon"


def test_verify_icon_lists_the_closest_icon_without_failing(tmp_path: Path) -> None:
    (tmp_path / "mappings").mkdir()
    cell = (
        '<mxCell id="n1" value="Cloud CDN" style="image;html=1;aspect=fixed;image=assets/vendor/'
        'gcp-category/Category Icons/Networking/SVG/Networking-512-color-rgb.svg" vertex="1" '
        'parent="1"><mxGeometry x="0" y="0" width="78" height="78" as="geometry"/></mxCell>'
    )
    path = tmp_path / "d.drawio"
    path.write_text(
        '<mxfile><diagram id="d" name="p"><mxGraphModel><root><mxCell id="0"/>'
        f'<mxCell id="1" parent="0"/>{cell}</root></mxGraphModel></diagram></mxfile>',
        encoding="utf-8",
    )
    report = verify_drawio(str(path), str(tmp_path))
    assert [w["code"] for w in report["warnings"]] == ["closest-icon"]  # type: ignore[index]
    assert report["unresolved"] == 0


# --- container_runtime and command (FB-76, FB-79) ------------------------------------


@pytest.mark.parametrize("role", ["container_runtime", "command"])
def test_new_role_is_in_every_vocabulary(role: str) -> None:
    assert role in DRAW_ROLES
    assert role in ROLES
    assert role in AWS
    assert lane_of(role)
    assert role not in ROLE_SCOPE
    assert resolve_icon(role, "aws")["style_string"]
    assert INDEX["roles"][role]["aws"]["source"] != "unresolved"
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


def test_new_roles_use_existing_pack_files_and_no_other_profile() -> None:
    assert (
        "Res_Amazon-Elastic-Container-Service_Container-1_48.svg"
        in AWS["container_runtime"]["style"]
    )
    assert "Arch_AWS-Command-Line-Interface_48.svg" in AWS["command"]["style"]
    # The packs ship no such glyph for these profiles: they stay unmapped, never a look-alike.
    assert "container_runtime" not in K8S
    for provider in ("azure", "gcp"):
        for role in ("container_runtime", "command"):
            assert INDEX["roles"][role][provider]["source"] == "unresolved"


# --- build-icon-sets --check ---------------------------------------------------------


def test_check_fails_on_a_stale_manifest_even_when_packs_are_missing(tmp_path: Path) -> None:
    from rule_engine import build_icon_sets_cli as bics

    (tmp_path / MANIFEST_FILE).write_text("{}\n", encoding="utf-8")
    rc = bics.main(
        [
            "--check",
            "--allow-missing",
            "--asset-root",
            str(tmp_path / "no-packs"),
            "--out",
            str(tmp_path / "icon-index.json"),
        ]
    )
    assert rc == bics.EXIT_FAIL
