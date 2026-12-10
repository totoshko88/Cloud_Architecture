"""Oracle / linter parity and the residual icon crossing (1.20.0, FB-HM-15, FB-HM-3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from rule_engine import geometry as geo
from rule_engine.drawio_model import parse_drawio
from rule_engine.geometry import Box
from rule_engine.layout import pipeline
from rule_engine.layout.model import DiagramSpec, EdgeSpec, NodeSpec, PlacedDiagram, PlacedEdge
from rule_engine.layout.pipeline import LayoutError, layout
from rule_engine.layout.postcheck import postcheck, with_postcheck
from rule_engine.layout.repair import _serialize_candidate
from tests.hypermark_fixtures import build_xml, cicd_spec, lint_findings


def _geometry(text: str) -> geo.DiagramGeometry:
    return geo.build_geometry(parse_drawio(text, path="<test>.drawio")[0])


# --- FB-HM-15 --------------------------------------------------------------------------


def test_strict_layout_of_the_five_node_fan_out_returns() -> None:
    """One external actor fanning out to four services used to raise ``corridor-sharing``."""
    placed = layout(cicd_spec(minimal=True), strict=True)
    assert placed.layout_warnings == ()
    assert placed.degraded is False


def test_oracle_and_final_document_agree_on_corridor_sharing() -> None:
    """The finished document has no shared corridor, and neither has the oracle's
    serialisation once it is built the way ``build_diagram`` finishes a figure."""
    spec = cicd_spec(minimal=True)
    placed = layout(spec, strict=True)
    labels = dict(spec.node_labels)
    oracle = _geometry(_serialize_candidate(placed, labels, caption_safe=True))
    final = _geometry(build_xml(spec))
    assert geo.check_corridor_sharing(oracle) == geo.check_corridor_sharing(final) == []


def test_the_plain_oracle_document_is_the_one_that_disagreed() -> None:
    """Documents why the retry judges the finished document: the plain oracle
    serialisation of the same placement still carries the pair."""
    spec = cicd_spec(minimal=True)
    placed = layout(spec, strict=False)
    plain = _geometry(_serialize_candidate(placed))
    final = _geometry(build_xml(spec))
    assert geo.check_corridor_sharing(final) == []
    assert geo.check_corridor_sharing(plain), "the plain oracle document keeps the pair"


def test_final_document_lints_without_a_shared_corridor(tmp_path: Path) -> None:
    findings = lint_findings(tmp_path, build_xml(cicd_spec(minimal=True)))
    assert not [f for f in findings if f["rule"] == "corridor-sharing"]


def test_a_warning_the_oracle_does_not_own_still_re_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """A strict failure whose relaxed layout carries a post-layout finding is not rescued."""
    spec = cicd_spec(minimal=True)
    real = pipeline._layout_once

    def fake(spec_: DiagramSpec, legacy: bool = False, **kw: object) -> PlacedDiagram:
        if kw.get("strict"):
            raise LayoutError("forced")
        from dataclasses import replace

        return replace(
            real(spec_, legacy, **kw),  # type: ignore[arg-type]
            layout_warnings=("edge-routing: ('e1', 'knee-through-x')",),
            degraded=True,
        )

    monkeypatch.setattr(pipeline, "_layout_once", fake)
    with pytest.raises(LayoutError, match="forced"):
        layout(spec, strict=True)


# --- FB-HM-3 ---------------------------------------------------------------------------


def _crossing() -> PlacedDiagram:
    """a -> b with a waypoint run through an unrelated third node ``c``."""
    nodes = (
        NodeSpec(id="a", role="lambda_function", lane="workers", region="", slot=0),
        NodeSpec(id="c", role="lambda_function", lane="workers", region="", slot=1),
        NodeSpec(id="b", role="lambda_function", lane="workers", region="", slot=2),
    )
    edge = EdgeSpec("e1", "a", "b", "1")
    spec = DiagramSpec(
        "x",
        "x",
        "left-right",
        nodes,
        (edge,),
        (),
        ("Flow", "1. a to b"),
        "aws crossing — 111111111111 / us-east-1 | 2026-12-09 | v1",
    )
    boxes = {
        "a": Box("a", 100, 200, 78, 78),
        "c": Box("c", 320, 200, 78, 78),
        "b": Box("b", 540, 200, 78, 78),
    }
    routed = PlacedEdge(edge, (1.0, 0.5), (0.0, 0.5), [(240, 239), (480, 239)])
    return PlacedDiagram(spec, boxes, {}, [routed], 700, 200)


def test_postcheck_reports_an_icon_crossing() -> None:
    lines, blocking = postcheck(_crossing())
    assert blocking
    assert [ln for ln in lines if ln.startswith("edge-routing:") and "through-c" in ln]


def test_an_icon_crossing_sets_degraded_and_a_layout_warning() -> None:
    placed = with_postcheck(_crossing())
    assert placed.degraded is True
    assert any(w.startswith("edge-routing:") for w in placed.layout_warnings)


def test_a_clean_route_adds_no_edge_routing_warning() -> None:
    clean = _crossing()
    clean.edges[0].points[:] = [(240, 139), (480, 139)]
    assert not [ln for ln in postcheck(clean)[0] if ln.startswith("edge-routing:")]
