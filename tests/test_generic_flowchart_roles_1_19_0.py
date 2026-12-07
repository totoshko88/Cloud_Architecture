"""1.19.0 (FB-17): the generic profile declares the flowchart decision / start /
terminator shapes, so ``rule-engine-verify-icon`` accepts them."""

from __future__ import annotations

from pathlib import Path

import pytest

from rule_engine.icon_refs import load_sources
from rule_engine.verify_icon import verify_drawio

_ROOT = Path(__file__).resolve().parents[1]
_SHAPES = ("decision", "start_1", "terminator")


def _drawio(shape: str) -> str:
    return (
        '<mxfile><diagram name="p"><mxGraphModel><root><mxCell id="0"/>'
        '<mxCell id="1" parent="0"/>'
        f'<mxCell id="n" value="N" style="shape=mxgraph.flowchart.{shape};whiteSpace=wrap;html=1;" '
        'vertex="1" parent="1"><mxGeometry x="10" y="10" width="78" height="78" as="geometry"/>'
        "</mxCell></root></mxGraphModel></diagram></mxfile>"
    )


@pytest.mark.parametrize("shape", _SHAPES)
def test_flowchart_shape_is_a_declared_generic_shape(shape):
    assert f"mxgraph.flowchart.{shape}" in load_sources(_ROOT).generic_shapes


@pytest.mark.parametrize("shape", _SHAPES)
def test_verify_icon_accepts_flowchart_shape(shape, tmp_path):
    p = tmp_path / "f.drawio"
    p.write_text(_drawio(shape), encoding="utf-8")
    report = verify_drawio(str(p), workspace_root=str(_ROOT))
    refs = [r for r in report["references"] if shape in r["reference"]]
    assert refs and all(r["status"] == "resolved" for r in refs), report
