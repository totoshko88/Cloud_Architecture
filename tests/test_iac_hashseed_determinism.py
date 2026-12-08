"""The ingest and the diagram drawn from it must not depend on ``PYTHONHASHSEED``.

One subprocess per seed ingests every CloudFormation, SAM, Terraform JSON and ARM (Bicep) fixture, draws each Snapshot
(without the raster export, and with the topology when the template has a VPC) and hashes every byte written; the digests must be
equal. Modelled on ``tests/test_lint_hashseed_determinism.py``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "iac" / "cloudformation"
TERRAFORM = ROOT / "tests" / "fixtures" / "iac" / "terraform"
BICEP = ROOT / "tests" / "fixtures" / "iac" / "bicep"
SEEDS = ("0", "1", "12345")

_CODE = """
import hashlib, sys, tempfile
from pathlib import Path
from rule_engine.iac.cli import main
from rule_engine.draw_cli import generate
import json

digest = hashlib.sha256()
cases = [("cloudformation", t) for t in sorted(Path(sys.argv[1]).glob("cfn-*"))]
cases += [("cloudformation", t) for t in sorted(Path(sys.argv[1]).glob("sam-*"))]
cases += [("terraform", t) for t in sorted(Path(sys.argv[2]).glob("tf-*.json"))]
cases += [("bicep", t) for t in sorted(Path(sys.argv[3]).glob("bicep-*.json"))]
for source, template in cases:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        assert main(["--from", source, "--input", str(template), "--out", str(out),
                     "--boundary-id", "b", "--region", "us-east-1", "--topology"]) == 0
        (snap,) = sorted(out.glob("inventory-*"))
        rels = json.loads((out / "relationships.json").read_text())
        provider = "azure" if source == "bicep" else "aws"
        generate(snap, provider, "landscape", out / "dia", rels, export=False)
        topo_file = out / "topology.json"
        if topo_file.exists() and source != "bicep":
            topo = json.loads(topo_file.read_text())
            generate(snap, "aws", "landscape", out / "dia-topo", rels, export=False,
                     topology=topo)
        for path in sorted(out.rglob("*")):
            if path.is_file():
                digest.update(path.relative_to(out).as_posix().encode())
                digest.update(path.read_bytes())
# Phase 7: the large generated input, aggregated and split (both ways).
sys.path.insert(0, sys.argv[4])
from test_iac_aggregate_split import template
big = Path(tempfile.mkdtemp()) / "big.json"
big.write_text(json.dumps(template(3, 25, 2, link=False)))
for extra in (["--aggregate"], ["--split", "vpc", "--topology"], ["--aggregate", "--split", "module"]):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        rc = main(["--from", "cloudformation", "--input", str(big), "--out", str(out),
                   "--boundary-id", "b", "--region", "us-east-1", *extra])
        assert rc in (0, 2), rc
        for path in sorted(out.rglob("*")):
            if path.is_file():
                digest.update(path.relative_to(out).as_posix().encode())
                digest.update(path.read_bytes())
print(digest.hexdigest())
"""


def _digest(seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            _CODE,
            str(FIXTURES),
            str(TERRAFORM),
            str(BICEP),
            str(ROOT / "tests"),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip().splitlines()[-1]


def test_fixtures_exist() -> None:
    assert len(list(FIXTURES.glob("cfn-*"))) == 6
    assert len(list(FIXTURES.glob("sam-*"))) == 2


def test_terraform_fixtures_exist() -> None:
    assert len(list(TERRAFORM.glob("tf-*.json"))) == 6


def test_bicep_fixtures_exist() -> None:
    assert len(list(BICEP.glob("bicep-*.json"))) == 6


def test_ingest_and_draw_are_byte_identical_across_hash_seeds() -> None:
    digests = {seed: _digest(seed) for seed in SEEDS}
    assert len(set(digests.values())) == 1, digests
