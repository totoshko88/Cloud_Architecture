"""1.16.0 lint rules: colour-blind, edge-protocol, edge-bends, back-edges, stale-diagram."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import cvd, edge_metrics
from rule_engine.cli import EXIT_USAGE, main
from rule_engine.geometry.model import Box, DiagramGeometry, EdgeGeom
from rule_engine.linter import Artifact, lint

rgb = st.tuples(*[st.integers(0, 255)] * 3)


def _findings(art: Artifact, rule: str):
    return [f for f in lint(art)["findings"] if f["rule"] == rule]


# --------------------------------------------------------------------------- colour-blind


def _cell(cid, color, kind="edge", label="", **style):
    return {"id": cid, "kind": kind, "label": label, "style": {"strokeColor": color, **style}}


def test_red_green_collapse_is_flagged():
    found = cvd.colour_blind_findings([_cell("a", "#FF0000"), _cell("b", "#00AA00")])
    assert len(found) == 1
    ids, reason = found[0]
    assert ids == ["a", "b"]
    assert reason.startswith("colour-blind:") and "#00AA00" in reason and "#FF0000" in reason


def test_dash_style_separates_a_collapsing_pair():
    cells = [_cell("a", "#FF0000"), _cell("b", "#00AA00", dashed="1")]
    assert cvd.colour_blind_findings(cells) == []


def test_non_numeric_label_separates_but_flow_marker_does_not():
    assert (
        cvd.colour_blind_findings(
            [_cell("a", "#FF0000", label="primary"), _cell("b", "#00AA00", label="standby")]
        )
        == []
    )
    assert cvd.colour_blind_findings(
        [_cell("a", "#FF0000", label="1"), _cell("b", "#00AA00", label="2")]
    )


def test_arrowhead_separates():
    cells = [_cell("a", "#FF0000", endArrow="open"), _cell("b", "#00AA00", endArrow="block")]
    assert cvd.colour_blind_findings(cells) == []


def test_distinct_in_every_vision_is_quiet():
    assert cvd.colour_blind_findings([_cell("a", "#000000"), _cell("b", "#FFFFFF")]) == []
    assert cvd.colour_blind_findings([_cell("a", "#000000"), _cell("b", "#5A6B7B")]) == []


def test_unresolvable_and_none_colours_are_skipped():
    cells = [_cell("a", "default"), _cell("b", "none", kind="ring"), _cell("c", "#FF0000")]
    assert cvd.colour_blind_findings(cells) == []


def test_edge_without_stroke_is_black():
    cells = [
        {"id": "a", "kind": "edge", "label": "", "style": {}},
        _cell("b", "#000001"),
    ]
    assert cvd.colour_blind_findings(cells) == []  # same class to normal vision


def test_rule_through_lint_is_a_warning():
    art = Artifact(
        kind="diagram",
        is_drawio=True,
        cvd_cells=[_cell("a", "#FF0000"), _cell("b", "#00AA00")],
    )
    (f,) = _findings(art, "colour-blind")
    assert f["severity"] == "WARNING" and f["offenders"] == ["a", "b"]
    assert _findings(Artifact(kind="diagram", is_drawio=True, cvd_cells=[]), "colour-blind") == []


@given(rgb, rgb)
def test_delta_e_is_symmetric_and_zero_on_identity(a, b):
    assert cvd.delta_e(a, b) == pytest.approx(cvd.delta_e(b, a))
    assert cvd.delta_e(a, a) == 0.0


@given(rgb, rgb, st.sampled_from(sorted(cvd.MATRICES)))
def test_collapsing_pairs_are_symmetric_and_simulation_stays_in_gamut(a, b, d):
    assert cvd.collapsing_deficiencies(a, b) == cvd.collapsing_deficiencies(b, a)
    assert all(0 <= c <= 255 for c in cvd.simulate(a, d))


# --------------------------------------------------------------------------- edge-protocol


def _geo(edges, flow=None):
    """Two nodes in different containers, plus a third beside the first."""
    nodes = {"a": Box("a", 10, 10, 78, 78), "b": Box("b", 310, 10, 78, 78)}
    nodes["c"] = Box("c", 110, 10, 78, 78)
    containers = {"vpc": Box("vpc", 0, 0, 200, 200)}
    return DiagramGeometry(
        nodes=nodes,
        containers=containers,
        edges=[
            EdgeGeom(eid, s, t, True, (1, 0.5), (0, 0.5), label=lab) for eid, s, t, lab in edges
        ],
    )


def test_crossing_edges_use_container_membership():
    geo = _geo([("e1", "a", "c", "1"), ("e2", "a", "b", "2")])
    assert edge_metrics.crossing_edges(geo) == ["e2"]


def test_protocol_in_label_or_flow_step_is_accepted():
    geo = _geo([("e2", "a", "b", "HTTPS")])
    assert edge_metrics.missing_protocol(geo, None) == []
    geo = _geo([("e2", "a", "b", "2")])
    assert edge_metrics.missing_protocol(geo, ["Flow", "2. A calls B over gRPC"]) == []
    assert edge_metrics.missing_protocol(geo, ["Flow", "2. A calls B"]) == ["e2"]
    assert edge_metrics.missing_protocol(geo, ["Flow", "1. A calls B over gRPC"]) == ["e2"]


def test_peering_label_and_container_endpoints_are_exempt():
    assert edge_metrics.missing_protocol(_geo([("e", "a", "b", "peering")]), None) == []
    assert edge_metrics.missing_protocol(_geo([("e", "a", "vpc", "")]), None) == []


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("HTTPS", True),
        ("sends via gRPC", True),
        ("httpsify", False),
        ("calls B", False),
        ("", False),
    ],
)
def test_has_protocol_is_a_word_match(text, ok):
    assert edge_metrics.has_protocol(text) is ok


def test_edge_protocol_rule_through_lint():
    art = Artifact(kind="diagram", is_drawio=True, geometry=_geo([("e2", "a", "b", "2")]))
    (f,) = _findings(art, "edge-protocol")
    assert f["severity"] == "WARNING" and f["offenders"] == ["e2"]


# --------------------------------------------------------------------------- edge-bends / back-edges


def test_bend_count():
    assert edge_metrics.bend_count([(0, 0), (10, 0)]) == 0
    assert edge_metrics.bend_count([(0, 0), (5, 0), (10, 0)]) == 0  # collinear
    assert edge_metrics.bend_count([(0, 0), (10, 0), (10, 10)]) == 1
    assert edge_metrics.bend_count([(0, 0), (10, 0), (10, 0), (10, 10), (20, 10)]) == 2  # repeat
    assert edge_metrics.bend_count([]) == 0


@given(st.lists(st.tuples(st.integers(-50, 50), st.integers(-50, 50)), max_size=12))
def test_bend_count_is_translation_invariant_and_bounded(pts):
    shifted = [(x + 7, y - 3) for x, y in pts]
    n = edge_metrics.bend_count(pts)
    assert n == edge_metrics.bend_count(shifted)
    assert 0 <= n <= max(len(pts) - 2, 0)


def test_bends_rule_threshold_is_strict():
    def geo(n_points):
        pts = [(100 + 20 * i, 100 + (20 if i % 2 else 0)) for i in range(n_points)]
        e = EdgeGeom("e", "a", "b", True, (1, 0.5), (0, 0.5), points=pts)
        return DiagramGeometry(
            nodes={"a": Box("a", 0, 0, 78, 78), "b": Box("b", 500, 0, 78, 78)}, edges=[e]
        )

    # the polyline is contact + points + contact; count against the limit
    few = geo(2)
    many = geo(9)
    assert edge_metrics.excessive_bends(few) == []
    ((eid, n),) = edge_metrics.excessive_bends(many)
    assert eid == "e" and n > edge_metrics.MAX_BENDS
    art = Artifact(kind="diagram", is_drawio=True, geometry=many)
    (f,) = _findings(art, "edge-bends")
    assert f["severity"] == "WARNING" and f["offenders"] == ["e"]


def _back_geo(n_back, n_fwd):
    nodes = {
        "a": Box("a", 400, 0, 78, 78),
        "b": Box("b", 0, 0, 78, 78),
        "c": Box("c", 800, 0, 78, 78),
    }
    edges = [EdgeGeom(f"b{i}", "a", "b", True, (1, 0.5), (0, 0.5)) for i in range(n_back)]
    edges += [EdgeGeom(f"f{i}", "a", "c", True, (1, 0.5), (0, 0.5)) for i in range(n_fwd)]
    return DiagramGeometry(nodes=nodes, edges=edges)


def test_back_edges_need_count_and_share():
    assert edge_metrics.excessive_back_edges(_back_geo(2, 0)) is None  # under the count floor
    assert edge_metrics.excessive_back_edges(_back_geo(3, 6)) is None  # share exactly 1/3
    assert edge_metrics.excessive_back_edges(_back_geo(3, 5)) == (["b0", "b1", "b2"], 8)
    art = Artifact(kind="diagram", is_drawio=True, geometry=_back_geo(3, 1))
    (f,) = _findings(art, "back-edges")
    assert f["reason"] == "back-edges:3/4" and f["severity"] == "WARNING"


def test_upward_edge_is_back_only_in_north_south_diagrams():
    nodes = {"a": Box("a", 0, 400, 78, 78), "b": Box("b", 0, 0, 78, 78)}
    edges = [EdgeGeom(f"e{i}", "a", "b", True, (0.5, 0), (0.5, 1)) for i in range(3)]
    geo = DiagramGeometry(nodes=nodes, edges=edges)
    assert edge_metrics.back_edges(geo)[0] == []
    assert len(edge_metrics.back_edges(geo, "network")[0]) == 3


# --------------------------------------------------------------------------- stale-diagram


@pytest.mark.parametrize(
    ("review", "today", "stale"),
    [
        ("2026-12-01", "2026-12-02", True),
        ("2026-12-02", "2026-12-02", False),  # the review day itself is not stale
        ("2027-01-01", "2026-12-02", False),
        ("2026-12-01", None, False),  # no injected clock
        (None, "2026-12-02", False),
        ("soon", "2026-12-02", False),  # malformed: frontmatter owns it
    ],
)
def test_is_stale(review, today, stale):
    assert edge_metrics.is_stale(review, today) is stale


def test_stale_rule_uses_only_the_injected_clock():
    art = Artifact(kind="diagram", is_drawio=True, review_date="2020-01-01", today="2026-12-02")
    (f,) = _findings(art, "stale-diagram")
    assert f["severity"] == "WARNING" and f["reason"] == "next-review-date:2020-01-01<2026-12-02"
    assert (
        _findings(
            Artifact(kind="diagram", is_drawio=True, review_date="2020-01-01"), "stale-diagram"
        )
        == []
    )


def test_frontmatter_review_date_accepts_date_and_string():
    import datetime

    assert (
        edge_metrics.frontmatter_review_date({"next_review_date": datetime.date(2027, 1, 2)})
        == "2027-01-02"
    )
    assert edge_metrics.frontmatter_review_date({"next_review_date": "2027-01-02"}) == "2027-01-02"
    assert edge_metrics.frontmatter_review_date({}) is None
    assert edge_metrics.frontmatter_review_date(None) is None


@given(st.dates(), st.dates())
def test_is_stale_matches_date_order(a, b):
    assert edge_metrics.is_stale(a.isoformat(), b.isoformat()) is (a < b)


# --------------------------------------------------------------------------- CLI edge


EXAMPLE = "examples/generic/01-generic-reference-architecture.drawio"


def _cli_rules(capsys, monkeypatch, root, *args):
    import json

    monkeypatch.chdir(root)
    main(["--file", EXAMPLE, "--format", "json", "--workspace-root", str(root), *args])
    return {f["rule"] for r in json.loads(capsys.readouterr().out) for f in r["findings"]}


def test_cli_today_flag_drives_stale_diagram(capsys, monkeypatch):
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    assert "stale-diagram" not in _cli_rules(capsys, monkeypatch, root, "--today", "2026-12-02")
    assert "stale-diagram" in _cli_rules(capsys, monkeypatch, root, "--today", "2099-01-01")


def test_cli_rejects_a_bad_today(capsys, monkeypatch):
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    monkeypatch.chdir(root)
    assert (
        main(["--file", EXAMPLE, "--today", "yesterday", "--workspace-root", str(root)])
        == EXIT_USAGE
    )
