"""The committed SEP ``.drawio`` fixtures match what their builders write.

``scripts/regen_sep_fixtures.py --check`` regenerates every
``tests/fixtures/sep/scripts/build_*.py`` output in a temp copy of the fixture
tree (right cwd, ``PYTHONHASHSEED=0``, icon packs from ``assets/vendor``) and
exits 1 on any byte difference. Without the fetched icon packs the output
differs by construction (path references instead of embedded data URIs), so the
script exits 2 and the test is skipped, as in ``tests/test_generators_fresh.py``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_SCRIPT = _REPO / "scripts" / "regen_sep_fixtures.py"

pytestmark = [pytest.mark.sep, pytest.mark.slow]


def test_sep_fixtures_are_fresh() -> None:
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT), "--check"],
        cwd=_REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 2:
        pytest.skip("icon packs not fetched under assets/vendor")
    assert proc.returncode == 0, proc.stdout + proc.stderr
