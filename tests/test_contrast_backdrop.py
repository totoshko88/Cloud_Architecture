"""Backdrop model of ``text-contrast`` / ``line-contrast`` (1.18.0): the page
background and a filled parent container replace the fixed white page."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rule_engine import contrast as c
from rule_engine.cli import parse_artifacts
from rule_engine.linter import lint

rgb = st.tuples(*[st.integers(0, 255)] * 3)


def _hex(c3):
    return "#{:02x}{:02x}{:02x}".format(*c3)


def _doc(background: str | None, body: str) -> str:
    attr = f' background="{background}"' if background is not None else ""
    return (
        f'<mxGraphModel{attr}><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
        f"{body}</root></mxGraphModel>"
    )


_NODES = (
    '<mxCell id="a" value="A" style="rounded=1;fillColor=none;fontColor={font};" '
    'vertex="1" parent="1"><mxGeometry x="0" y="0" width="80" height="40" as="geometry"/></mxCell>'
    '<mxCell id="b" value="B" style="rounded=1;fillColor=none;fontColor={font};" vertex="1" parent="1">'
    '<mxGeometry x="200" y="0" width="80" height="40" as="geometry"/></mxCell>'
    '<mxCell id="e1" style="edgeStyle=orthogonalEdgeStyle;strokeColor={stroke};" edge="1" '
    'parent="1" source="a" target="b"><mxGeometry relative="1" as="geometry"/></mxCell>'
)


def _findings(tmp_path, background, stroke, font):
    p = tmp_path / "d.drawio"
    p.write_text(_doc(background, _NODES.format(stroke=stroke, font=font)))
    (art,) = parse_artifacts(str(p))
    return {f["rule"]: f for f in lint(art)["findings"]}


def test_dark_page_with_light_strokes_and_text_is_clean(tmp_path):
    found = _findings(tmp_path, "#1E1E1E", "#FFFFFF", "#FFFFFF")
    assert "line-contrast" not in found
    assert "text-contrast" not in found


def test_dark_page_with_dark_strokes_and_text_is_flagged(tmp_path):
    found = _findings(tmp_path, "#1E1E1E", "#222222", "#222222")
    assert "line-contrast" in found
    assert "text-contrast" in found


def test_light_page_behaviour_unchanged(tmp_path):
    for bg in (None, "none", "#FFFFFF"):
        found = _findings(tmp_path, bg, "#FFFFFF", "#FFFFFF")
        assert "line-contrast" in found, bg
        assert "text-contrast" in found, bg
        found = _findings(tmp_path, bg, "#000000", "#000000")
        assert "line-contrast" not in found and "text-contrast" not in found, bg


def test_unresolvable_page_background_is_skipped(tmp_path):
    found = _findings(tmp_path, "default", "#FFFFFF", "#FFFFFF")
    assert "line-contrast" not in found
    assert "text-contrast" not in found


def test_filled_parent_container_is_the_backdrop(tmp_path):
    body = (
        '<mxCell id="c" value="" style="fillColor=#000000;" vertex="1" parent="1">'
        '<mxGeometry width="400" height="200" as="geometry"/></mxCell>'
        '<mxCell id="n" value="N" style="fontColor=#FFFFFF;fillColor=none;" vertex="1" parent="c">'
        '<mxGeometry x="10" y="10" width="80" height="40" as="geometry"/></mxCell>'
        '<mxCell id="m" value="M" style="fontColor=#FFFFFF;fillColor=none;" vertex="1" parent="1">'
        '<mxGeometry x="500" y="10" width="80" height="40" as="geometry"/></mxCell>'
    )
    p = tmp_path / "d.drawio"
    p.write_text(_doc(None, body))
    (art,) = parse_artifacts(str(p))
    hit = {f["rule"]: f for f in lint(art)["findings"]}["text-contrast"]
    # white-on-black inside the container passes; white-on-page outside fails
    assert list(hit["offenders"]) == ["m"]


def test_backdrop_for_walks_to_nearest_filled_ancestor():
    class _Cell:
        def __init__(self, parent, style, vertex=True):
            self.parent, self.style_map, self.vertex = parent, style, vertex

    cells = {
        "1": _Cell("0", {}),
        "outer": _Cell("1", {"fillColor": "#112233"}),
        "mid": _Cell("outer", {"fillColor": "none"}),
        "leaf": _Cell("mid", {}),
        "odd": _Cell("1", {"fillColor": "default"}),
        "kid": _Cell("odd", {}),
    }
    assert c.backdrop_for(cells, "leaf", "#FFFFFF") == (0x11, 0x22, 0x33)
    assert c.backdrop_for(cells, "outer", "#101010") == (16, 16, 16)
    assert c.backdrop_for(cells, "kid", None) is None  # unresolvable fill: skipped
    assert c.backdrop_for(cells, "1", "none") == c.PAGE_BACKGROUND


@given(rgb)
def test_default_backdrop_is_white(fg):
    style = {"strokeColor": _hex(fg)}
    assert c.line_contrast_of(style) == c.line_contrast_of(style, c.PAGE_BACKGROUND)


@given(rgb, rgb)
def test_line_contrast_follows_given_backdrop(stroke, backdrop):
    style = {"strokeColor": _hex(stroke)}
    assert c.line_contrast_of(style, backdrop) == c.contrast_ratio(stroke, backdrop)
