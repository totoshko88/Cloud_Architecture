"""Terraform HCL ingest (``--from terraform`` with ``.tf`` files / directories).

``.tf`` parsing needs the optional ``python-hcl2`` extra (``pip install
'rule-engine[iac-hcl]'``); tests that need it skip without it. ``.tf.json`` and the
missing-extra message are tested either way. Fixtures live in
``tests/fixtures/iac/terraform-hcl/``; ``web-tier`` pairs with the plan JSON
``tests/fixtures/iac/terraform/tf-1-plan-web-tier.json``. Regenerate the goldens
after a deliberate change with::

    python tests/test_iac_terraform_hcl.py --regen
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from rule_engine import cli as lint_cli
from rule_engine import snapshot_gate
from rule_engine.draw_cli import generate
from rule_engine.iac import cli as ingest_cli
from rule_engine.iac import terraform_hcl as hcl
from rule_engine.iac.limits import IngestError, Limits

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "iac" / "terraform-hcl"
JSON_FIXTURES = ROOT / "tests" / "fixtures" / "iac" / "terraform"
EXPECTED = FIXTURES / "expected"
LIMITS = Limits()
HAVE_HCL2 = importlib.util.find_spec("hcl2") is not None
needs_hcl2 = pytest.mark.skipif(not HAVE_HCL2, reason="optional extra python-hcl2 not installed")

#: Fixture directory -> needs python-hcl2 (``tfjson`` is plain JSON).
CASES = {"web-tier": True, "count-for-each": True, "secrets": True, "tfjson": False}
GOLDEN_CASES = [
    pytest.param(name, marks=needs_hcl2 if needs else ()) for name, needs in CASES.items()
]
HCL_CASES = [name for name, needs in CASES.items() if needs]


def run_ingest(inputs: list[Path], out: Path, *extra: str) -> int:
    args = ["--from", "terraform", "--out", str(out), "--region", "us-east-1", "--topology"]
    for path in inputs:
        args += ["--input", str(path)]
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return ingest_cli.main([*args, *extra])


def ingest_case(name: str, out: Path) -> int:
    return run_ingest([FIXTURES / name], out, "--boundary-id", "hcl-" + name)


def tree(out: Path) -> dict[str, str]:
    return {
        p.relative_to(out).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(out.rglob("*"))
        if p.is_file()
    }


def snapshot_dir(out: Path) -> Path:
    (found,) = sorted(out.glob("inventory-*"))
    return found


def _json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _failures(out: Path) -> dict[str, list[dict[str, str]]]:
    data = _json(snapshot_dir(out) / "failures.json")
    assert isinstance(data, dict)
    return data


def _pairs(out: Path) -> set[tuple[str, str, str]]:
    rels = _json(out / "relationships.json")
    assert isinstance(rels, list)
    return {(r["source"], r["target"], r["kind"]) for r in rels}


def _drawn_ids(out: Path) -> list[str]:
    return sorted(
        r["id"]
        for f in snapshot_dir(out).glob("*.json")
        if f.name != "failures.json"
        for r in _json(f)["resources"]  # type: ignore[index]
    )


# --------------------------------------------------------------------------- #
# Goldens and gates
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", GOLDEN_CASES)
def test_ingest_matches_golden_tree(name: str, tmp_path: Path) -> None:
    assert ingest_case(name, tmp_path) == 0
    assert tree(tmp_path) == _json(EXPECTED / f"{name}.tree.json")


@pytest.mark.parametrize("name", GOLDEN_CASES)
def test_snapshot_passes_the_gate_and_the_diagram_lints_clean(name: str, tmp_path: Path) -> None:
    ingest_case(name, tmp_path)
    report = snapshot_gate.check_snapshot(snapshot_dir(tmp_path))
    assert report.ok, [str(f) for f in report.findings]
    rels = _json(tmp_path / "relationships.json")
    flat = generate(
        snapshot_dir(tmp_path), "aws", "landscape", tmp_path / "dia", rels, export=False
    )
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lint_cli.main(["--file", str(flat["drawio"]), "--json"])
    data = json.loads(buf.getvalue())
    report_json = data[0] if isinstance(data, list) else data
    assert report_json["eligible_for_publication"] is True, report_json["findings"]


# --------------------------------------------------------------------------- #
# HCL vs plan JSON of the same stack
# --------------------------------------------------------------------------- #


@needs_hcl2
def test_hcl_and_plan_json_of_one_stack_give_the_same_nodes_edges_and_topology(
    tmp_path: Path,
) -> None:
    assert ingest_case("web-tier", tmp_path / "h") == 0
    assert (
        run_ingest(
            [JSON_FIXTURES / "tf-1-plan-web-tier.json"],
            tmp_path / "p",
            "--boundary-id",
            "hcl-web-tier",
        )
        == 0
    )
    assert _drawn_ids(tmp_path / "h") == _drawn_ids(tmp_path / "p")
    assert _pairs(tmp_path / "h") == _pairs(tmp_path / "p")
    assert _json(tmp_path / "h" / "topology.json") == _json(tmp_path / "p" / "topology.json")
    h_fail = {(f["address"], f["reason"]) for f in _failures(tmp_path / "h")["failures"]}
    p_fail = {(f["address"], f["reason"]) for f in _failures(tmp_path / "p")["failures"]}
    assert h_fail == p_fail


@needs_hcl2
def test_where_hcl_and_plan_json_differ(tmp_path: Path) -> None:
    ingest_case("web-tier", tmp_path / "h")
    run_ingest(
        [JSON_FIXTURES / "tf-1-plan-web-tier.json"], tmp_path / "p", "--boundary-id", "hcl-web-tier"
    )
    h_notes = {(n["address"], n["reason"]) for n in _failures(tmp_path / "h")["notes"]}
    p_notes = {(n["address"], n["reason"]) for n in _failures(tmp_path / "p")["notes"]}
    # A plan knows what it deletes; a configuration has no notion of it. A configuration
    # has module calls, whose resources it cannot see; the plan lists them expanded.
    assert p_notes - h_notes == {("aws_s3_bucket.old_logs", "planned-delete")}
    assert h_notes - p_notes == {("module.extra", "module-not-expanded")}
    # Digests differ: the plan holds computed values, the configuration expressions.
    h_tree, p_tree = tree(tmp_path / "h"), tree(tmp_path / "p")
    key = next(k for k in h_tree if k.endswith("aws-instance-web/resource.json"))
    assert h_tree[key] != p_tree[key]


# --------------------------------------------------------------------------- #
# Addresses, count / for_each, references
# --------------------------------------------------------------------------- #


@needs_hcl2
def test_count_and_for_each_literals_expand_to_terraform_addresses(tmp_path: Path) -> None:
    ingest_case("count-for-each", tmp_path)
    assert _drawn_ids(tmp_path) == [
        "aws_instance.bastion",
        "aws_instance.uses_module",
        "aws_instance.web[0]",
        "aws_instance.web[1]",
        "aws_lambda_function.handler",
        'aws_s3_bucket.data["logs.archive"]',
        "aws_s3_bucket.dyn",
        'aws_sqs_queue.q["orders"]',
        'aws_sqs_queue.q["refunds"]',
    ]
    notes = {(n["address"], n["reason"]) for n in _failures(tmp_path)["notes"]}
    assert {
        ("aws_s3_bucket.dyn", "count-unexpanded"),
        ("aws_s3_bucket.off", "count-zero"),
        ("aws_lambda_function.handler", "for-each-unexpanded"),
        ("module.svc", "module-not-expanded"),
    } <= notes
    # An indexed reference names one instance; nothing is evaluated or guessed.
    assert _pairs(tmp_path) == {
        ("aws_lambda_function.handler", 'aws_sqs_queue.q["orders"]', "reference"),
    }


@needs_hcl2
def test_unresolved_references_are_notes_not_edges(tmp_path: Path) -> None:
    ingest_case("count-for-each", tmp_path)
    details = {
        n["detail"] for n in _failures(tmp_path)["notes"] if n["reason"] == "unresolved-reference"
    }
    assert details == {
        "aws_missing_thing.x (no such resource)",
        "module.svc (module output is not followed)",
    }


@needs_hcl2
def test_references_in_strings_dynamic_blocks_and_meta_arguments() -> None:
    refs = hcl.body_references(
        {
            "depends_on": ["${aws_vpc.dep}"],
            "count": "${length(aws_subnet.c)}",
            "name": '"aws_vpc.in_a_literal"',
            "a": '"x-${aws_vpc.interp.id}"',
            "b": '${lookup(var.m, "aws_vpc.quoted")}',
            "c": "${[for rule_item in var.r : rule_item.id]}",
            "d": "${aws_subnet.s[0].id}",
            "e": "${aws_subnet.s[*].id}",
            "dynamic": [
                {'"blk_x"': {"for_each": "${var.v}", "content": [{"k": "${blk_x.value}"}]}}
            ],
        }
    )
    assert refs == ["aws_subnet.s", "aws_subnet.s[0]", "aws_vpc.interp"]


@needs_hcl2
def test_output_is_independent_of_input_order_and_file_names(tmp_path: Path) -> None:
    src = FIXTURES / "web-tier"
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "one.tf").write_text((src / "network.tf").read_text(encoding="utf-8"), encoding="utf-8")
    (a / "two.tf").write_text((src / "main.tf").read_text(encoding="utf-8"), encoding="utf-8")
    (b / "one.tf").write_text((src / "main.tf").read_text(encoding="utf-8"), encoding="utf-8")
    (b / "two.tf").write_text((src / "network.tf").read_text(encoding="utf-8"), encoding="utf-8")
    run_ingest([a], tmp_path / "oa", "--boundary-id", "x")
    run_ingest([b / "two.tf", b / "one.tf"], tmp_path / "ob", "--boundary-id", "x")
    assert tree(tmp_path / "oa") == tree(tmp_path / "ob")


# --------------------------------------------------------------------------- #
# Directory handling and secrets
# --------------------------------------------------------------------------- #


@needs_hcl2
def test_directory_input_skips_dot_terraform_and_never_reads_tfvars(tmp_path: Path) -> None:
    ingest_case("web-tier", tmp_path)
    blob = "".join(tree(tmp_path).values())
    assert "from_dot_terraform" not in blob
    assert "Hcl-DotTerraform-Never-Read-0104" not in blob
    assert "Hcl-Tfvars-Secret-Never-Read-0103" not in blob
    files, _ = hcl.collect_files([FIXTURES / "web-tier"])
    assert [f.name for f in files] == ["main.tf", "network.tf"]


def test_a_variable_file_is_refused_by_name(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="variable files are never read"):
        hcl.collect_files([FIXTURES / "web-tier" / "prod.auto.tfvars"])
    assert run_ingest([FIXTURES / "web-tier" / "prod.auto.tfvars"], tmp_path) == 2


@needs_hcl2
def test_no_secret_from_hcl_reaches_any_output_file(tmp_path: Path) -> None:
    for name in HCL_CASES:
        assert ingest_case(name, tmp_path / name) == 0
    blob = "".join("".join(tree(tmp_path / n).values()) for n in HCL_CASES)
    for canary in (
        "LeakCanary",
        "eyJhbGci",
        "AKIAIOSFODNN7EXAMPLE",
        "HclModuleSourceToken0102",
        "Hcl-Variable-Default-Secret-0101",
        "10.0.0.0/16",
    ):
        assert canary not in blob, canary
    secrets_blob = "".join(tree(tmp_path / "secrets").values())
    assert '"DB_PASSWORD": "[REDACTED]"' in secrets_blob
    assert '"team": "payments"' in secrets_blob
    assert "x-${var.leak}" not in secrets_blob


def test_tf_json_leaks_nothing_and_needs_no_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "hcl2", None)  # as if python-hcl2 were not installed
    assert ingest_case("tfjson", tmp_path) == 0
    blob = "".join(tree(tmp_path).values())
    assert "HclJsonLeakCanary" not in blob
    assert _drawn_ids(tmp_path) == ["aws_instance.web"]
    topo = _json(tmp_path / "topology.json")
    assert isinstance(topo, dict)
    assert {(m["node"], m["container"]) for m in topo["members"]} == {
        ("aws-instance-web", "aws_subnet.b[1]")
    }
    tags = [r for r in tree(tmp_path).items() if r[0].endswith("resource.json")]
    assert tags


# --------------------------------------------------------------------------- #
# Missing extra, malformed input, budgets, safety
# --------------------------------------------------------------------------- #


def test_missing_extra_gives_a_clear_message_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "hcl2", None)
    rc = ingest_cli.main(
        [
            "--from",
            "terraform",
            "--input",
            str(FIXTURES / "web-tier"),
            "--out",
            str(tmp_path / "o"),
        ]
    )
    err = capsys.readouterr().err
    assert rc == 2
    assert "rule-engine[iac-hcl]" in err and "python-hcl2" in err
    assert "Traceback" not in err
    assert not (tmp_path / "o").exists() or not list((tmp_path / "o").iterdir())


@needs_hcl2
def test_invalid_hcl_is_an_ingest_error_that_does_not_echo_the_source(tmp_path: Path) -> None:
    (tmp_path / "bad.tf").write_text(
        'resource "aws_s3_bucket" "a" {\n  secret = "Hcl-Bad-Source-Canary-0401"\n',
        encoding="utf-8",
    )
    with pytest.raises(IngestError, match=r"bad\.tf: not valid HCL at line") as info:
        hcl.parse_paths([tmp_path], LIMITS)
    assert "Canary" not in str(info.value)


@needs_hcl2
def test_duplicate_resource_across_files_is_refused(tmp_path: Path) -> None:
    for name in ("a.tf", "b.tf"):
        (tmp_path / name).write_text('resource "aws_s3_bucket" "x" {}\n', encoding="utf-8")
    with pytest.raises(IngestError, match="declared in a.tf and b.tf"):
        hcl.parse_paths([tmp_path], LIMITS)


@needs_hcl2
def test_budgets(tmp_path: Path) -> None:
    (tmp_path / "a.tf").write_text(
        'resource "aws_s3_bucket" "x" {\n  count = 50\n}\n', encoding="utf-8"
    )
    with pytest.raises(IngestError, match="exceeds --max-resources"):
        hcl.parse_paths([tmp_path], Limits(max_resources=10))
    with pytest.raises(IngestError, match="larger than --max-bytes"):
        hcl.parse_paths([tmp_path], Limits(max_bytes=10))
    (tmp_path / "a.tf").write_text(
        'resource "aws_s3_bucket" "x" {\n  a = ' + "[" * 80 + "]" * 80 + "\n}\n", encoding="utf-8"
    )
    with pytest.raises(IngestError):
        hcl.parse_paths([tmp_path], LIMITS)


def test_empty_directory_and_mixed_inputs_are_refused(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="no .tf or .tf.json"):
        hcl.collect_files([tmp_path])
    assert (
        run_ingest([FIXTURES / "tfjson", JSON_FIXTURES / "tf-1-plan-web-tier.json"], tmp_path) == 2
    )


def test_malformed_tf_json_is_refused(tmp_path: Path) -> None:
    (tmp_path / "a.tf.json").write_text('{"resource": {"aws_s3_bucket": 3}}', encoding="utf-8")
    with pytest.raises(IngestError, match=r"a\.tf\.json"):
        hcl.parse_paths([tmp_path], LIMITS)


@needs_hcl2
def test_both_count_and_for_each_is_refused(tmp_path: Path) -> None:
    (tmp_path / "a.tf").write_text(
        'resource "aws_s3_bucket" "x" {\n  count = 1\n  for_each = {}\n}\n', encoding="utf-8"
    )
    with pytest.raises(IngestError, match="both set"):
        hcl.parse_paths([tmp_path], LIMITS)


@needs_hcl2
def test_ingest_makes_no_subprocess_or_socket_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("ingest must not spawn a process or open a socket")

    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(socket, "socket", boom)
    for name in CASES:
        assert ingest_case(name, tmp_path / name) == 0


@needs_hcl2
def test_strict_types_exits_2_on_an_unmapped_hcl_type(tmp_path: Path) -> None:
    assert run_ingest([FIXTURES / "secrets"], tmp_path, "--strict-types") == 2


# --------------------------------------------------------------------------- #
# Determinism across PYTHONHASHSEED
# --------------------------------------------------------------------------- #

_CODE = """
import hashlib, sys, tempfile
from pathlib import Path
from rule_engine.iac.cli import main

digest = hashlib.sha256()
for case in sys.argv[2:]:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        assert main(["--from", "terraform", "--input", str(Path(sys.argv[1]) / case),
                     "--out", str(out), "--boundary-id", "b", "--region", "us-east-1",
                     "--topology"]) == 0
        for path in sorted(out.rglob("*")):
            if path.is_file():
                digest.update(path.relative_to(out).as_posix().encode())
                digest.update(path.read_bytes())
print(digest.hexdigest())
"""


def _digest(seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(ROOT / "src")}
    cases = list(CASES) if HAVE_HCL2 else ["tfjson"]
    proc = subprocess.run(
        [sys.executable, "-c", _CODE, str(FIXTURES), *cases],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip().splitlines()[-1]


def test_output_does_not_depend_on_pythonhashseed() -> None:
    digests = {seed: _digest(seed) for seed in ("0", "1", "12345")}
    assert len(set(digests.values())) == 1, digests


def _regen() -> None:  # pragma: no cover - maintenance helper
    import tempfile

    for name in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            ingest_case(name, Path(tmp))
            EXPECTED.mkdir(exist_ok=True)
            payload = json.dumps(tree(Path(tmp)), indent=2, sort_keys=True) + "\n"
            (EXPECTED / f"{name}.tree.json").write_text(payload, encoding="utf-8")


if __name__ == "__main__":  # pragma: no cover
    if "--regen" in sys.argv:
        _regen()
