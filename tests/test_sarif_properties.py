"""Property tests for ``rule_engine.sarif`` (SARIF 2.1.0 rendering)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.linter import RULE_SPECS
from rule_engine.sarif import build_sarif, dumps, relative_uri, sarif_level

ROOT = Path(__file__).resolve().parent.parent
RULESET = (ROOT / ".kiro" / "steering" / "diagram-lint.md").read_text(encoding="utf-8")
WS = "/ws/root"

KNOWN = ["CRITICAL", "ERROR", "WARNING", "INFO", "NOTE"]
seg = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-.", min_size=1, max_size=8).filter(
    lambda s: s not in {".", ".."}
)
rel_paths = st.lists(seg, min_size=1, max_size=4).map("/".join)
rules = st.one_of(st.sampled_from(sorted(RULE_SPECS)), st.sampled_from(["x-custom", "y-other"]))
offenders = st.lists(
    st.one_of(
        st.text(alphabet="abc0123-", min_size=1, max_size=6),
        st.integers(1, 999).map(lambda n: f"line:{n}"),
    ),
    max_size=3,
)
findings = st.fixed_dictionaries(
    {
        "rule": rules,
        "severity": st.sampled_from([*KNOWN, "weird"]),
        "offenders": offenders,
        "reason": st.text(alphabet="abc :-", max_size=10),
    }
)
records = st.fixed_dictionaries(
    {
        "file": rel_paths,
        "label": st.one_of(rel_paths, st.tuples(rel_paths, seg).map("#".join)),
        "findings": st.lists(findings, max_size=4),
    }
)
record_lists = st.lists(records, max_size=4)


def _build(recs):
    return build_sarif(recs, RULESET, WS)


@given(record_lists)
def test_output_round_trips_through_json(recs):
    log = _build(recs)
    assert json.loads(json.dumps(log)) == log
    assert json.loads(dumps(log)) == log


@given(record_lists)
def test_dumps_is_deterministic(recs):
    assert dumps(_build(recs)) == dumps(_build(recs))


@given(record_lists, st.randoms(use_true_random=False))
def test_record_order_does_not_change_output(recs, rnd):
    shuffled = list(recs)
    rnd.shuffle(shuffled)
    assert dumps(_build(recs)) == dumps(_build(shuffled))


@given(record_lists, st.randoms(use_true_random=False))
def test_finding_order_does_not_change_output(recs, rnd):
    flipped = []
    for r in recs:
        fs = list(r["findings"])
        rnd.shuffle(fs)
        flipped.append({**r, "findings": fs})
    assert dumps(_build(recs)) == dumps(_build(flipped))


@given(record_lists)
def test_rule_index_points_at_same_rule_id(recs):
    (run,) = _build(recs)["runs"]
    table = run["tool"]["driver"]["rules"]
    for res in run["results"]:
        assert table[res["ruleIndex"]]["id"] == res["ruleId"]


@given(record_lists)
def test_rules_are_sorted_unique_and_cover_every_result(recs):
    (run,) = _build(recs)["runs"]
    ids = [r["id"] for r in run["tool"]["driver"]["rules"]]
    assert ids == sorted(set(ids))
    assert set(RULE_SPECS) <= set(ids)
    assert {r["ruleId"] for r in run["results"]} <= set(ids)


@given(record_lists)
def test_levels_are_sarif_levels(recs):
    (run,) = _build(recs)["runs"]
    assert {r["level"] for r in run["results"]} <= {"error", "warning", "note"}
    for rule in run["tool"]["driver"]["rules"]:
        assert rule["defaultConfiguration"]["level"] in {"error", "warning", "note"}


@given(record_lists)
def test_one_result_per_finding(recs):
    (run,) = _build(recs)["runs"]
    assert len(run["results"]) == sum(len(r["findings"]) for r in recs)


@given(record_lists)
def test_result_uris_are_relative_posix(recs):
    (run,) = _build(recs)["runs"]
    for res in run["results"]:
        uri = res["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        assert not uri.startswith("/")
        assert "\\" not in uri
        assert ":" not in uri


@given(record_lists)
def test_line_offenders_become_regions_not_logical_locations(recs):
    (run,) = _build(recs)["runs"]
    for res in run["results"]:
        loc = res["locations"][0]
        names = [x["name"] for x in loc.get("logicalLocations", [])]
        assert not any(re.fullmatch(r"line:\d+", n) for n in names)
        if "region" in loc["physicalLocation"]:
            assert loc["physicalLocation"]["region"]["startLine"] >= 1


@given(record_lists)
def test_no_host_paths_or_timestamps_in_output(recs):
    text = dumps(_build(recs))
    assert WS not in text
    assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:", text)


@given(record_lists)
def test_log_envelope_is_fixed(recs):
    log = _build(recs)
    assert log["version"] == "2.1.0"
    assert len(log["runs"]) == 1
    assert log["runs"][0]["tool"]["driver"]["name"] == "rule-engine-lint"


# --------------------------------------------------------------- sarif_level


@given(st.sampled_from(KNOWN), st.sampled_from(["", "x", "y"]))
def test_level_mapping_total_and_case_insensitive(sev, _pad):
    assert sarif_level(sev) in {"error", "warning", "note"}
    assert sarif_level(sev.lower()) == sarif_level(sev)


@given(st.text(max_size=10))
def test_level_never_raises_and_stays_in_set(sev):
    assert sarif_level(sev) in {"error", "warning", "note"}


# --------------------------------------------------------------- relative_uri


@given(rel_paths)
def test_relative_path_is_kept_posix_and_idempotent(p):
    out = relative_uri(p, WS)
    assert not out.startswith("/") and "\\" not in out
    assert relative_uri(out, WS) == out


@given(rel_paths)
def test_absolute_path_inside_root_becomes_relative(p):
    assert relative_uri(f"{WS}/{p}", WS) == relative_uri(p, WS)


@given(rel_paths)
def test_absolute_path_outside_root_keeps_only_file_name(p):
    out = relative_uri(f"/elsewhere/{p}", WS)
    assert "/" not in out and out == p.rsplit("/", 1)[-1]


@given(rel_paths, st.sampled_from("CDEZ"))
def test_windows_paths_never_leak_drive_or_backslash(p, drive):
    out = relative_uri(f"{drive}:\\" + p.replace("/", "\\"), WS)
    assert "\\" not in out and ":" not in out and "/" not in out


@given(rel_paths, st.integers(0, 3))
def test_parent_traversal_is_collapsed_to_a_name(p, depth):
    out = relative_uri("../" * (depth + 1) + p, WS)
    assert ".." not in out.split("/")
    assert not out.startswith("/")
