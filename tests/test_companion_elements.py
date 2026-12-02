"""``companion-elements``: node labels and Flow steps against the companion."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.linter import Artifact, Edge, lint


def _findings(**kw):
    art = Artifact(kind="diagram", is_drawio=True, **kw)
    return [f for f in lint(art)["findings"] if f["rule"] == "companion-elements"]


def _nodes(*labels):
    return [(f"n{i}", lab, "1") for i, lab in enumerate(labels)]


def test_label_present_in_any_case_and_punctuation():
    assert not _findings(
        node_cells=_nodes("api-gateway", "RDS"), companion_text="The **API Gateway** fronts rds."
    )


def test_missing_label_is_reported_by_cell_id():
    f = _findings(
        node_cells=_nodes("api-gateway", "queue"),
        companion_text="Only the api gateway is described.",
    )
    assert f[0]["offenders"] == ["n1"] and f[0]["severity"] == "WARNING"
    assert f[0]["reason"] == "labels-missing:1"


def test_whole_word_match_only():
    assert _findings(node_cells=_nodes("db"), companion_text="The dbms is described.")


def test_multiline_label_matches_on_one_line_and_standby_suffix():
    assert not _findings(node_cells=_nodes("RDS\n(primary)"), companion_text="rds is the database")
    assert not _findings(node_cells=_nodes("RDS-standby"), companion_text="rds is the database")


def test_symbol_only_label_is_skipped():
    assert not _findings(node_cells=_nodes("★"), companion_text="nothing")


def test_landscape_is_not_judged():
    assert not _findings(
        node_cells=_nodes("missing"), companion_text="x", diagram_class="landscape"
    )


def test_no_companion_or_no_nodes_is_skipped():
    assert not _findings(node_cells=_nodes("a"), companion_text=None)
    assert not _findings(node_cells=None, companion_text="x")


def _flow(companion, cited=None):
    return _findings(
        node_cells=_nodes("api"),
        companion_text=companion,
        companion_cited_markers=cited,
        edges=[Edge(source="a", target="b", label="1"), Edge(source="b", target="c", label="2")],
        flow_legend_lines=["Flow", "1. api calls db", "2. db replies to api"],
        flow_source="canvas",
    )


def test_steps_not_judged_when_companion_cites_no_markers():
    assert not _flow("The api is described.")


def test_uncited_step_reported_when_companion_cites_markers():
    f = _flow("The api is described. Marker 1 is the call.", cited=[1])
    assert f[0]["offenders"] == ["step-2"] and f[0]["reason"] == "steps-missing:2"


def test_marker_range_and_quoted_description_cover_steps():
    assert not _flow("api. markers 1-2 trace it.", cited=[1])
    assert not _flow("api. (1) then db replies to api. ", cited=[1])


def test_steps_in_companion_are_not_judged():
    art = Artifact(
        kind="diagram",
        is_drawio=True,
        node_cells=_nodes("api"),
        companion_text="api",
        companion_cited_markers=[1],
        edges=[Edge(source="a", target="b", label="2")],
        flow_legend_lines=["Flow", "2. x"],
        flow_source="companion",
    )
    assert not [f for f in lint(art)["findings"] if f["rule"] == "companion-elements"]


@given(st.text(alphabet="abcdefgh -_", min_size=1, max_size=12))
def test_label_always_appears_in_a_companion_that_quotes_it(label):
    assert not _findings(node_cells=_nodes(label), companion_text=f"intro {label} outro")
