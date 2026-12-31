#!/usr/bin/env python3
"""Regenerate (or check) the committed SEP ``.drawio`` fixtures.

``tests/fixtures/sep/scripts/build_*.py`` write the SEP fixtures, but they only
work with the right environment: the cwd must be a copy of ``tests/fixtures/sep``
(the SEP-only roles come from ``<cwd>/mappings/local``), ``PYTHONHASHSEED`` must
be fixed, and the icon packs must be reachable under ``<cwd>/assets/vendor``.
Nothing compared the builders' output with the committed files, so the fixtures
went stale (see CHANGELOG). This script owns that environment.

Usage::

    python scripts/regen_sep_fixtures.py            # regenerate, write the .drawio back
    python scripts/regen_sep_fixtures.py --check    # write nothing; exit 1 on any byte difference

Exit codes: 0 fresh / regenerated; 1 a file differs or a builder failed; 2 the
icon packs under ``assets/vendor`` are not fetched (a build-environment
condition, reported as SKIPPED by the test). PNGs are not touched.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SEP = REPO / "tests" / "fixtures" / "sep"
VENDOR = REPO / "assets" / "vendor"
#: Packs the builders read from the repo checkout (the SEP-only ones ship in the
#: fixture's own ``assets/vendor``).
PACKS = (
    "aws-icons",
    "azure-icons",
    "gcp-category",
    "gcp-core",
    "k8s-icons",
    "oci-stencils",
    "oci-style",
)
HASHSEED = "0"
#: Set by ``--hashseed`` (the output must not depend on it; default 0).
_seed = [HASHSEED]


def _prepare(work: Path) -> None:
    """Copy the fixture tree to ``work`` and link the repo icon packs into it."""
    shutil.copytree(SEP, work, ignore=shutil.ignore_patterns("separch"), symlinks=True)
    vend = work / "assets" / "vendor"
    vend.mkdir(parents=True, exist_ok=True)
    for pack in PACKS:
        link = vend / pack
        if not link.exists():
            link.symlink_to(VENDOR / pack)


def _run(script: Path, work: Path) -> tuple[str, int, str]:
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = _seed[0]
    env["PYTHONPATH"] = os.pathsep.join(
        [str(REPO / "src"), *([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])]
    )
    proc = subprocess.run(
        [sys.executable, str(script)],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return script.name, proc.returncode, (proc.stdout + proc.stderr)[-2000:]


def regenerate(work: Path) -> list[str]:
    """Run every builder in ``work``; return failure messages (empty = all ok)."""
    scripts = sorted((work / "scripts").glob("build_*.py"))
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, rc, tail in pool.map(lambda s: _run(s, work), scripts):
            if rc != 0:
                failures.append(f"{name}: exit {rc}\n{tail}")
    return failures


def _drawio_files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*.drawio"))
        if "separch" not in p.relative_to(root).parts
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 on any difference")
    ap.add_argument(
        "--hashseed", default=HASHSEED, help="PYTHONHASHSEED for the builders (default 0)"
    )
    args = ap.parse_args(argv)
    _seed[0] = str(args.hashseed)

    missing = [p for p in PACKS if not (VENDOR / p).is_dir()]
    if missing:
        print(
            "SKIPPED: icon packs not fetched under assets/vendor: "
            + ", ".join(missing)
            + " (run scripts/fetch_assets.py)",
            file=sys.stderr,
        )
        return 2

    with tempfile.TemporaryDirectory(prefix="sepgen-") as tmp:
        work = Path(tmp) / "sep"
        _prepare(work)
        failures = regenerate(work)
        if failures:
            print("builder failures:\n" + "\n".join(failures), file=sys.stderr)
            return 1
        new = _drawio_files(work)
    old = _drawio_files(SEP)
    changed = sorted(n for n in new if old.get(n) != new[n])
    gone = sorted(n for n in old if n not in new)
    if args.check:
        for n in changed:
            print(f"STALE   tests/fixtures/sep/{n}")
        for n in gone:
            print(f"NOT-BUILT tests/fixtures/sep/{n}")
        if changed or gone:
            print(
                f"{len(changed) + len(gone)} SEP fixture(s) differ; "
                "run: python scripts/regen_sep_fixtures.py",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {len(new)} SEP .drawio fixtures are fresh")
        return 0
    for n in changed:
        (SEP / n).write_bytes(new[n])
        print(f"wrote   tests/fixtures/sep/{n}")
    print(f"{len(changed)} written, {len(new) - len(changed)} unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
