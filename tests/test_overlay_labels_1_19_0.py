"""Overlay display labels (FB-03, 1.19.0): opt-in, the machine token stays the key."""

from __future__ import annotations

import pytest

from rule_engine import diagram_layout as dl
from rule_engine.cli import parse_artifacts
from rule_engine.linter import lint

_ICON = dl.builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;"
    "fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"
)
_TITLE = "aws t — 123456789012 / us-east-1 | 2026-10-19 | v1"
_TERM = "spec-required-not-deployed"
_LABELS = {_TERM: "Not deployed until recovery"}


def _nodes():
    return [
        dl.Node("a", "a", 200, 200, render=_ICON, overlay=_TERM),
        dl.Node("b", "b", 500, 200, render=_ICON),
    ]


def _build(legend_lines=None, **kw):
    edges = [dl.Edge("e1", "a", "b", "1", exit=(1.0, 0.5), entry=(0.0, 0.5))]
    return dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[],
        nodes=_nodes(),
        edges=edges,
        flow_lines=["Flow", "1. step"],
        legend_x=900,
        legend_lines=legend_lines,
        page_w=1400,
        page_h=1100,
        **kw,
    )


def _findings(tmp_path, text):
    p = tmp_path / "t.drawio"
    p.write_text(text, encoding="utf-8")
    result = lint(parse_artifacts(str(p))[0])
    return {f["rule"]: f for f in result["findings"]}


def test_default_build_has_no_label_token():
    assert "overlaylabel" not in _build()
    assert _build(overlay_labels=None) == _build()


def test_label_is_written_next_to_the_token():
    text = _build(overlay_labels=_LABELS)
    assert f"overlay={_TERM};overlaylabel=Not deployed until recovery" in text


def test_standard_legend_wording_is_unchanged_without_labels():
    line = dl.overlay_legend_lines(_nodes())[0]
    assert line == dl.OVERLAY_LEGEND_LINES[_TERM]


def test_labelled_legend_line_replaces_the_token():
    line = dl.overlay_legend_lines(_nodes(), overlay_labels=_LABELS)[0]
    assert line.startswith("Not deployed until recovery = ") and _TERM not in line


def test_legend_with_only_the_label_passes_coverage_and_rendered(tmp_path):
    legend = ("Legend", *dl.overlay_legend_lines(_nodes(), overlay_labels=_LABELS))
    found = _findings(tmp_path, _build(legend_lines=legend, overlay_labels=_LABELS))
    assert "overlay-legend-coverage" not in found
    assert "overlay-rendered" not in found


def test_legend_with_the_token_still_passes_without_labels(tmp_path):
    legend = ("Legend", *dl.overlay_legend_lines(_nodes()))
    found = _findings(tmp_path, _build(legend_lines=legend))
    assert "overlay-legend-coverage" not in found


def test_legend_with_neither_fails_naming_the_token(tmp_path):
    found = _findings(
        tmp_path, _build(legend_lines=("Legend", "solid = flow"), overlay_labels=_LABELS)
    )
    f = found["overlay-legend-coverage"]
    assert f["offenders"] == [_TERM]
    assert f["reason"] == f"undocumented-overlay:{_TERM}"


def test_label_inside_prose_does_not_count(tmp_path):
    legend = ("Legend", "note: nothing is Not deployed until recovery here")
    found = _findings(tmp_path, _build(legend_lines=legend, overlay_labels=_LABELS))
    assert "overlay-legend-coverage" in found


@pytest.mark.parametrize("bad", ["abc", "a;b c d", "x=y z", 'say "hi" ok', "two\nlines"])
def test_invalid_labels_are_rejected(bad):
    with pytest.raises(ValueError, match="overlay label"):
        _build(overlay_labels={_TERM: bad})


def test_a_nodes_own_label_wins():
    nodes = [dl.Node("a", "a", 0, 0, overlay=_TERM, overlay_label="Own label")]
    out = dl._with_overlay_labels(nodes, _LABELS)
    assert out[0].overlay_label == "Own label"
