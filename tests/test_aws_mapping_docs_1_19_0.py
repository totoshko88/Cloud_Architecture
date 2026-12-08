"""1.19.0 course feedback FB-01 / FB-02 / FB-08: AWS mapping vs its docs.

* FB-01 doc drift: the steering row for AWS must describe the format
  ``mappings/aws-icons.yaml`` actually emits (SVG ``image=`` paths, not the
  superseded ``resourceIcon`` stencil).
* FB-02: every AWS container caption reaches WCAG AA (4.5:1) on its own fill.
* FB-08: the outer ``aws_cloud`` container is declared and resolvable.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from rule_engine.contrast import contrast_ratio, parse_color
from rule_engine.icon_resolver import resolve_container

_ROOT = Path(__file__).resolve().parents[1]
_MAPPING = yaml.safe_load((_ROOT / "mappings" / "aws-icons.yaml").read_text(encoding="utf-8"))
_STEERING = (_ROOT / ".kiro" / "steering" / "asset-packs.md").read_text(encoding="utf-8")


def _aws_row() -> str:
    rows = [ln for ln in _STEERING.splitlines() if ln.startswith("| **aws** |")]
    assert len(rows) == 1
    return rows[0]


def test_aws_row_documents_the_svg_format_the_mapping_emits():
    row = _aws_row()
    # the documented prefix is present in the mapping's service styles
    prefix = re.search(r"image=(assets/vendor/aws-icons/)", row)
    assert prefix, "asset-packs.md AWS row must document the SVG image= path"
    styles = [e["style"] for e in _MAPPING["resources"].values() if "style" in e]
    assert any(f"image={prefix.group(1)}" in s for s in styles)
    assert "iconRef=" in row
    # resIcon survives only as a legacy note
    assert "resIcon" in row and "Legacy" in row
    # and the mapping no longer emits it for any resource
    assert not [s for s in styles if "resourceIcon" in s or "resIcon=" in s]


def _style_tokens(style: str) -> dict[str, str]:
    return dict(t.split("=", 1) for t in style.split(";") if "=" in t)


@pytest.mark.parametrize("kind", sorted(_MAPPING["containers"]))
def test_aws_container_caption_contrast_on_own_fill(kind):
    tok = _style_tokens(_MAPPING["containers"][kind]["style"])
    font = parse_color(tok.get("fontColor"))
    fill = parse_color(tok.get("fillColor")) or parse_color("#FFFFFF")
    if font is None:
        pytest.skip("no explicit caption colour")
    assert contrast_ratio(font, fill) >= 4.5, (kind, tok.get("fontColor"), tok.get("fillColor"))


def test_public_subnet_caption_colour_is_the_darkened_green():
    tok = _style_tokens(_MAPPING["containers"]["public_subnet"]["style"])
    assert tok["fontColor"] == "#1D6B0E"
    assert tok["fillColor"] == "#F2F6E8"


def test_aws_cloud_container_is_derived_from_the_account_style():
    cloud = resolve_container("aws_cloud", "aws")["style_string"]
    account = resolve_container("boundary", "aws")["style_string"]
    expected = account.replace("group_account", "group_aws_cloud_alt").replace("#CD2264", "#232F3E")
    assert cloud == expected
