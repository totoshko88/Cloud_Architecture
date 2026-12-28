"""Skin preset ``soft`` (Unreleased): borderless light grey Flow/Legend boxes.

Opt-in style channel only: the default Skin must stay byte-identical, and the
preset must change no geometry. No icon pack is needed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import diagram_layout as dl
from rule_engine.cli import main as lint_main
from rule_engine.diagram_layout import (
    DEFAULT_SKIN,
    SKIN_PRESETS,
    Edge,
    Node,
    Skin,
    build_diagram,
    text_cell,
)
from rule_engine.layout.base import SpecError

_TITLE = "aws t — 1 / r | 2026-10-19 | v1"
_STYLE = "image;html=1;aspect=fixed;verticalLabelPosition=bottom;verticalAlign=top"
_LINES = ("Flow", "1. a calls b and then waits for the answer to come back")


def _render(node: Node, parent_id: str) -> str:
    return (
        f'        <mxCell id="{node.id}" value="{node.label}" style="{_STYLE}" '
        f'vertex="1" parent="{parent_id}">\n'
        f'          <mxGeometry x="{node.x}" y="{node.y}" width="78" height="78" '
        'as="geometry" />\n        </mxCell>\n'
    )


def _build(skin: Skin | None = None) -> str:
    return build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[],
        nodes=[
            Node(id="a", label="a", x=120, y=120, render=_render),
            Node(id="b", label="b", x=460, y=120, render=_render),
        ],
        edges=[Edge(id="e1", source="a", target="b", marker="1")],
        flow_lines=list(_LINES),
        legend_x=700,
        page_w=1200,
        page_h=400,
        skin=skin,
    )


def _text_styles(text: str) -> list[str]:
    return re.findall(r'style="(text;html=1;align=left[^"]*)"', text)


def test_default_fields_and_byte_identity() -> None:
    """soft is the default; the classic preset is the old look, byte for byte."""
    assert DEFAULT_SKIN == Skin.preset("soft")
    assert DEFAULT_SKIN.furniture_fill == "#F2F3F3"
    assert DEFAULT_SKIN.furniture_font_color == "#232F3E"
    base = text_cell("legend", _LINES, 10, 20, 320, 200)
    assert text_cell("legend", _LINES, 10, 20, 320, 200, skin=DEFAULT_SKIN) == base
    assert "fontColor=#232F3E" in base and "fillColor=#F2F3F3" in base
    assert _build(DEFAULT_SKIN) == _build() == _build(Skin.preset("soft"))


def test_classic_preset_is_the_legacy_look() -> None:
    classic = Skin.preset("classic")
    assert classic.furniture_stroke == "black" and classic.furniture_font_color is None
    out = text_cell("legend", _LINES, 10, 20, 320, 200, skin=classic)
    assert "strokeColor=#000000" in out and "fillColor=#FFFFFF" in out
    assert "fontColor" not in out
    assert _build(classic) != _build()


def test_explicit_skin_args_win_over_default() -> None:
    out = text_cell("legend", _LINES, 0, 0, 100, 50, skin=Skin(furniture_stroke="light"))
    assert "strokeColor=#B3B3B3" in out and "fillColor=#F2F3F3" in out


def test_soft_preset_tokens() -> None:
    assert set(SKIN_PRESETS) == {"soft", "classic"}
    out = text_cell("legend", _LINES, 10, 20, 320, 200, skin=Skin.preset("soft"))
    assert "strokeColor=none" in out
    assert "fillColor=#F2F3F3" in out
    assert "fontColor=#232F3E" in out
    assert "strokeColor=#000000" not in out and "fillColor=#FFFFFF" not in out
    # the spacing tokens stay: only colours change
    assert "spacingLeft=10" in out and "spacingBottom=10" in out


def test_soft_changes_style_only_not_geometry() -> None:
    def strip(t: str) -> str:
        t = t.replace("fontColor=#232F3E;", "")
        return re.sub(
            r"strokeColor=none;fillColor=#F2F3F3", "strokeColor=#000000;fillColor=#FFFFFF", t
        )

    soft = _build(Skin.preset("soft"))
    classic = _build(Skin.preset("classic"))
    assert soft != classic
    # every text box is rewritten and nothing else changes: undoing the colours
    # gives the default output byte for byte (so sizes and positions are equal)
    assert len(_text_styles(soft)) >= 2
    assert strip(soft) == classic


def test_soft_is_deterministic() -> None:
    assert _build(Skin.preset("soft")) == _build(Skin.preset("soft"))


def test_unknown_preset_refused() -> None:
    with pytest.raises(SpecError, match="unknown Skin preset"):
        Skin.preset("loud")


@pytest.mark.parametrize("bad", ["red", "#12", "#GGGGGG", "F2F3F3", "#F2F3F3F3", "", 5, None])
def test_bad_fill_refused(bad: object) -> None:
    with pytest.raises(SpecError, match="furniture_fill"):
        Skin(furniture_fill=bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", ["black", "#12", "#GGGGGG", "", 5])
def test_bad_font_color_refused(bad: object) -> None:
    with pytest.raises(SpecError, match="furniture_font_color"):
        Skin(furniture_font_color=bad)  # type: ignore[arg-type]


def test_explicit_colours_flow_through() -> None:
    out = text_cell(
        "legend",
        _LINES,
        0,
        0,
        100,
        50,
        skin=Skin(furniture_fill="#abc", furniture_font_color="#000"),
    )
    assert "fillColor=#abc" in out and "fontColor=#000;" in out
    assert out.index("fontColor=") < out.index("fillColor=")


_HEX = st.from_regex(r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})", fullmatch=True)


@given(fill=_HEX, font=st.one_of(st.none(), _HEX))
def test_property_valid_hex_accepted_and_emitted(fill: str, font: str | None) -> None:
    skin = Skin(furniture_fill=fill, furniture_font_color=font)
    out = text_cell("legend", _LINES, 0, 0, 100, 50, skin=skin)
    assert f"fillColor={fill}" in out
    assert ("fontColor=" in out) == (font is not None)


@given(
    bad=st.text(max_size=12).filter(
        lambda s: not re.fullmatch(r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})", s)
    )
)
def test_property_invalid_hex_refused(bad: str) -> None:
    with pytest.raises(SpecError):
        Skin(furniture_fill=bad)
    with pytest.raises(SpecError):
        Skin(furniture_font_color=bad)


def test_soft_lint_clean(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The soft boxes add no finding the default boxes do not already have."""

    def lint(text: str, name: str) -> set[str]:
        p = tmp_path / f"{name}.drawio"
        p.write_text(text, encoding="utf-8")
        capsys.readouterr()
        try:
            lint_main(["--file", str(p), "--format", "json", "--workspace-root", str(tmp_path)])
        except SystemExit:
            pass
        data = json.loads(capsys.readouterr().out)
        rows = data if isinstance(data, list) else [data]
        return {f["rule"] for r in rows for f in r.get("findings", [])}

    base = lint(_build(Skin.preset("classic")), "base")
    soft = lint(_build(Skin.preset("soft")), "soft")
    assert soft == base
    for rule in ("text-padding", "text-contrast", "line-contrast", "legend-placement"):
        assert rule not in soft


def test_dl_module_exports_unchanged() -> None:
    assert dl.Skin is Skin
