"""``caption_routing._admissible`` is memoised per planning run (FB-HM-14).

The cache must be byte-neutral: a golden builder produces the same bytes with
the cache on and off, and a cached run computes fewer admissibility verdicts
than it is asked for. The budget is spent per request, so both runs also ask
the same number of times.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

from rule_engine import caption_routing as cr

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


def _run(module: str, *, cache: bool, monkeypatch) -> tuple[str, int, int]:
    monkeypatch.setattr(cr, "_ADMISSIBLE_CACHE", cache)
    counts = {"asked": 0, "computed": 0}
    real_uncached = cr._admissible_uncached
    real_public = cr._admissible

    def count_uncached(*a, **k):
        counts["computed"] += 1
        return real_uncached(*a, **k)

    def count_public(*a, **k):
        counts["asked"] += 1
        return real_public(*a, **k)

    monkeypatch.setattr(cr, "_admissible_uncached", count_uncached)
    monkeypatch.setattr(cr, "_admissible", count_public)
    xml = importlib.import_module(module).build()
    return xml, counts["asked"], counts["computed"]


@pytest.mark.parametrize(
    "module",
    ["build_generic_example", "build_cross_cloud_example"],
)
def test_cache_is_byte_neutral(module, monkeypatch):
    on, asked_on, computed_on = _run(module, cache=True, monkeypatch=monkeypatch)
    off, asked_off, computed_off = _run(module, cache=False, monkeypatch=monkeypatch)
    assert asked_on > 0, "the example no longer reaches the finishing passes"
    assert on == off
    assert asked_on == asked_off
    assert computed_off == asked_off
    assert computed_on < asked_on
