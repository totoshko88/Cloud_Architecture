"""1.22.0 FB-HM-9: a blank line precedes each Flow section header in box mode."""

from __future__ import annotations

import os
import tempfile

from rule_engine import cli
from rule_engine import diagram_layout as dl

_ICON = dl.builtin_icon(
    "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;"
    "fillColor=#ED7100;strokeColor=#ffffff;aspect=fixed;html=1"
)
_TITLE = "aws t — 123456789012 / us-east-1 | 2026-10-19 | v1"


def test_blank_before_headers_helper() -> None:
    lines = ["Flow", "Ingest (1-2)", "1. a", "2. b", "Deliver (3)", "3. c"]
    out = dl._blank_before_headers(lines)
    assert list(out) == ["Flow", "", "Ingest (1-2)", "1. a", "2. b", "", "Deliver (3)", "3. c"]
    assert list(dl._blank_before_headers(["Flow", "1. a"])) == ["Flow", "1. a"]


def test_builder_gap_is_dropped_by_the_parser() -> None:
    xml = dl.build_diagram(
        diagram_id="t",
        diagram_name="t",
        title=_TITLE,
        boundaries=[dl.Boundary("boundary-vpc", "VPC", 100, 100, 160, 200)],
        nodes=[dl.Node("a", "A", 140, 160, _ICON)],
        edges=[],
        flow_lines=["Flow", "Ingest (1-1)", "1. a", "Out (2-2)", "2. b"],
        legend_x=900,
    )
    assert "Flow&#10;&#10;Ingest" in xml.replace("&#xa;", "&#10;") or "\n\nIngest" in xml
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "t.drawio")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(xml)
        flow = cli.parse_artifact(p).flow_legend_lines
    assert flow == ["Flow", "Ingest (1-1)", "1. a", "Out (2-2)", "2. b"]
