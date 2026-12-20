"""1.24.0 (FB-HM-7), default since 1.25.0: ``DiagramSpec.skirt_foreign`` skirts a foreign container.

The HA landscape's cross-region replication edge ``l11`` runs through the passive
VPC (``edge-crosses-container``). With ``skirt_foreign=True`` (the default) the finishing stage
moves that leg to a lane below the container. ``False`` opts out. No
icon assets are needed: the layout is serialised through the engine's own
adapter, with no icon resolution.
"""

from __future__ import annotations

import dataclasses
import functools
import os
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from ha_multiregion_common import LANDSCAPE_SPEC, _presented  # noqa: E402
from rule_engine import geometry as geo  # noqa: E402
from rule_engine.drawio_model import parse_drawio  # noqa: E402
from rule_engine.geometry import Box  # noqa: E402
from rule_engine.layout.base import SpecError, _validate_spec  # noqa: E402
from rule_engine.layout.pipeline import layout  # noqa: E402
from rule_engine.layout.repair import _serialize_candidate  # noqa: E402
from rule_engine.layout.skirt import (  # noqa: E402
    SKIRT_MARGIN,
    foreign_containers,
    skirt_trials,
)


@functools.cache
def _xml(skirt: bool) -> str:
    spec = dataclasses.replace(_presented(LANDSCAPE_SPEC), skirt_foreign=skirt)
    return _serialize_candidate(layout(spec, strict=True))


def _crossings(xml: str) -> list[tuple[str, str]]:
    g = geo.build_geometry(parse_drawio(xml, path="<skirt-test>.drawio")[0])
    return list(geo.check_edge_crosses_container(g))


def _l11_points(xml: str) -> list[tuple[float, float]]:
    g = geo.build_geometry(parse_drawio(xml, path="<skirt-test>.drawio")[0])
    return list(next(e for e in g.edges if e.id == "l11").points)


@pytest.fixture(scope="module")
def docs() -> tuple[str, str]:
    return _xml(False), _xml(True)


def test_default_has_the_crossing_and_flag_removes_it(docs):
    plain, skirted = docs
    assert any(eid == "l11" for eid, _ in _crossings(plain))
    assert _crossings(skirted) == []


def test_only_l11_moves(docs):
    plain, skirted = docs
    g0 = geo.build_geometry(parse_drawio(plain, path="<a>.drawio")[0])
    g1 = geo.build_geometry(parse_drawio(skirted, path="<b>.drawio")[0])
    moved = {
        e0.id
        for e0, e1 in zip(g0.edges, g1.edges, strict=True)
        if list(e0.points) != list(e1.points)
    }
    assert moved == {"l11"}


def test_skirt_lane_clears_the_vpc_and_keeps_rail_clearance(docs):
    _, skirted = docs
    pts = _l11_points(skirted)
    g = geo.build_geometry(parse_drawio(skirted, path="<c>.drawio")[0])
    vpc = g.containers["boundary-vpc-b"]
    lane_y = max(y for _, y in pts)
    assert lane_y >= vpc.bottom + SKIRT_MARGIN
    # The final vertical stays 50px from the target column (rails ratchet: > 40).
    tgt = g.nodes["obj_b"]
    assert pts[-1][0] <= tgt.x - 50


def test_default_is_true_and_false_opts_out(docs):
    plain, skirted = docs
    spec = _presented(LANDSCAPE_SPEC)
    assert spec.skirt_foreign is True
    assert _serialize_candidate(layout(spec, strict=True)) == skirted
    off = dataclasses.replace(spec, skirt_foreign=False)
    assert _serialize_candidate(layout(off, strict=True)) == plain


@pytest.mark.parametrize("seed", ["0", "1"])
def test_deterministic_across_hash_seeds(seed):
    code = (
        "import sys, dataclasses;"
        f"sys.path[:0]=[{str(ROOT / 'scripts')!r}, {str(ROOT / 'src')!r}];"
        "from ha_multiregion_common import LANDSCAPE_SPEC, _presented;"
        "from rule_engine.layout.pipeline import layout;"
        "from rule_engine.layout.repair import _serialize_candidate;"
        "s=dataclasses.replace(_presented(LANDSCAPE_SPEC), skirt_foreign=True);"
        "sys.stdout.write(_serialize_candidate(layout(s, strict=True)))"
    )
    env = {**os.environ, "PYTHONHASHSEED": seed}
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True
    ).stdout
    assert out == _xml(True)


@pytest.mark.parametrize("bad", ["yes", 1, None, "false"])
def test_invalid_value_is_a_spec_error(bad):
    spec = dataclasses.replace(_presented(LANDSCAPE_SPEC), skirt_foreign=bad)
    with pytest.raises(SpecError, match="skirt_foreign"):
        _validate_spec(spec)


# -- pure helpers -------------------------------------------------------------


def _box(i: str, x: float, y: float, w: float, h: float) -> Box:
    return Box(i, x, y, w, h)


@given(
    gap=st.integers(min_value=3, max_value=20),
    top=st.integers(min_value=5, max_value=30),
    height=st.integers(min_value=5, max_value=40),
)
def test_trials_clear_every_foreign_container(gap, top, height):
    g = 10
    src, tgt = _box("s", 0, 100, 78, 78), _box("t", (gap + 10) * g, 100, 78, 78)
    foe = _box("f", 100, top * g, (gap - 1) * g, height * g)
    mid = 140.0 if foe.y < 140 < foe.bottom else foe.y + 1
    pts = [(80.0, 140.0), (80.0, mid), (tgt.x - 30.0, mid), (tgt.x - 30.0, 140.0)]
    for trial in skirt_trials(pts, src, tgt, {"f": foe}):
        assert len(trial) == len(pts)
        y = trial[1][1]
        assert y <= foe.y - SKIRT_MARGIN or y >= foe.bottom + SKIRT_MARGIN
        assert trial[1][1] == trial[2][1]  # still a horizontal leg
        assert trial[0] == pts[0] and trial[-1][1] == pts[-1][1]  # endpoints keep their rows
        assert not foreign_containers(src, tgt, {"f": foe}, trial[1][0], trial[2][0], y)


@given(st.integers(min_value=0, max_value=50))
def test_no_foreign_container_means_no_trial(offset):
    src, tgt = _box("s", 0, 100, 78, 78), _box("t", 600, 100, 78, 78)
    pts = [(80.0, 140.0), (80.0, 300.0 + offset), (570.0, 300.0 + offset), (570.0, 140.0)]
    assert skirt_trials(pts, src, tgt, {}) == []
    assert skirt_trials(pts, src, tgt, {"own": _box("own", -10, 50, 800, 400)}) == []


def test_container_holding_an_endpoint_is_not_foreign():
    src, tgt = _box("s", 0, 100, 78, 78), _box("t", 600, 100, 78, 78)
    home = _box("home", -10, 90, 120, 100)  # holds src only
    assert foreign_containers(src, tgt, {"home": home}, 0, 700, 140) == []
