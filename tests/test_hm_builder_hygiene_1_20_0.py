"""Builder and hygiene fixes from a downstream project's feedback (1.20.0, FB-HM-2, 5, 10)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from rule_engine.geometry import LABEL_BAND, Box
from rule_engine.geometry.captions import node_caption_box
from rule_engine.layout.base import _bbox
from rule_engine.layout.pipeline import layout
from rule_engine.orthogonalise import edge_hygiene_text
from tests.hypermark_fixtures import build_xml, cicd_spec, lint_findings


def _rules(findings: list[dict[str, object]], rule: str) -> list[dict[str, object]]:
    return [f for f in findings if f["rule"] == rule]


# --- FB-HM-2: box / panel mode adds the Flow header ----------------------------------


def test_box_mode_without_a_flow_header_is_still_a_flow_cell(tmp_path: Path) -> None:
    spec = cicd_spec(minimal=True)
    body = tuple(spec.flow_lines[1:])
    for mode in ("box", "panel"):
        xml = build_xml(replace(spec, flow_steps=mode), flow_lines=body)
        hits = _rules(lint_findings(tmp_path, xml), "flow-steps-missing")
        assert 'id="flow-legend"' in xml
        assert not hits
        cell = xml.split('id="flow-legend"', 1)[1].split("</mxCell>", 1)[0]
        assert 'value="Flow&#10;1.' in cell


def test_a_flow_header_already_present_is_not_doubled() -> None:
    spec = cicd_spec(minimal=True)
    xml = build_xml(spec)
    assert xml.count("Flow&#10;1.") == 1
    assert "Flow&#10;Flow" not in xml


def test_header_check_is_case_insensitive_and_skips_blank_lines() -> None:
    spec = cicd_spec(minimal=True)
    xml = build_xml(spec, flow_lines=("", "flow", *spec.flow_lines[1:]))
    assert "Flow&#10;Flow" not in xml
    assert "flow&#10;Flow" not in xml


# --- FB-HM-5: hygiene keeps the first leg axis-aligned -------------------------------


@pytest.fixture(scope="module")
def cicd_xml() -> str:
    """The six-node figure, built once (its layout takes several seconds)."""
    return build_xml(cicd_spec())


def test_edge_hygiene_leaves_a_four_exit_actor_aligned(tmp_path: Path, cicd_xml: str) -> None:
    assert not _rules(lint_findings(tmp_path, cicd_xml), "edge-approach")
    hygiene, changed = edge_hygiene_text(cicd_xml)
    assert changed, "the four-exit face is redistributed by the hygiene pass"
    assert not _rules(lint_findings(tmp_path, hygiene), "edge-approach")


def test_edge_hygiene_contacts_on_a_distributed_face_are_on_the_grid(cicd_xml: str) -> None:
    hygiene, _ = edge_hygiene_text(cicd_xml)
    ys = []
    for part in hygiene.split('id="e')[1:]:
        style = part.split('style="', 1)[1].split('"', 1)[0]
        if "exitX=1;" in style:
            ys.append(float(style.split("exitY=")[1].split(";")[0]))
    assert len(ys) >= 4
    assert all(abs(y * 78 / 10 - round(y * 78 / 10)) < 0.01 for y in ys)
    assert len(set(ys)) == len(ys)


def test_edge_hygiene_is_idempotent(cicd_xml: str) -> None:
    once, _ = edge_hygiene_text(cicd_xml)
    twice, _ = edge_hygiene_text(once)
    assert once == twice


# --- FB-HM-10: container sizing sees the caption WIDTH ---------------------------------

_WIDE = "personalized-scripts-and-more"  # 29 chars: 203 px at 7 px/char, 62 px each side


def test_bbox_ignores_an_overhang_that_fits_the_padding() -> None:
    box = Box("n", 100, 200, 78, 78)
    plain = _bbox([box])
    assert _bbox([box], {"n": "nineteen-chars-long"}) == (plain[0], plain[1], plain[2], plain[3])
    assert _bbox([box], {"n": "short"}) == plain


def test_bbox_widens_by_a_sliver_beyond_the_padding() -> None:
    box = Box("n", 100, 200, 78, 78)
    label = "personalized-scripts"  # 20 chars: 31 px each side, one past the pad
    x0, _y0, x1, _y1 = _bbox([box], {"n": label})
    cap = node_caption_box(box, label, LABEL_BAND)
    assert x0 - 30 <= cap.x
    assert x1 + 30 >= cap.right
    assert x0 % 10 == 0 and x1 % 10 == 0
    assert _bbox([box], {"n": label}, widen=False) == _bbox([box])


def test_bbox_leaves_a_wide_overhang_to_the_wrap_and_fit_levers() -> None:
    """More than one grid step past the pad is not absorbed (SEP bounds are pinned)."""
    box = Box("n", 100, 200, 78, 78)
    assert _bbox([box], {"n": _WIDE}) == _bbox([box])


@pytest.mark.parametrize("node_id", ["stitching-workflow", "fargate-service"])
def test_container_holds_a_twenty_character_caption(node_id: str) -> None:
    """20 characters at 7 px each overhang a 78 px icon by 31 px, one more than the pad."""
    spec = cicd_spec(minimal=True)
    labels = dict(spec.node_labels)
    labels[node_id] = "personalized-scripts"
    spec = replace(spec, node_labels=tuple(sorted(labels.items())))
    placed = layout(spec, strict=False)
    assert not [w for w in placed.layout_warnings if "caption-outside-container" in str(w)]
