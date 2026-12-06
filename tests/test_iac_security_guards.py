"""Static-parse guarantees of ``rule_engine.iac``: no code execution, no network,
no subprocess, bounded input, no secret in the output."""

from __future__ import annotations

import ast
import socket
import subprocess
from pathlib import Path

import pytest

from rule_engine.iac import cli as ingest_cli
from rule_engine.iac import cloudformation as cfn
from rule_engine.iac.emit import Plan, _refuse_secrets
from rule_engine.iac.limits import IngestError, Limits
from rule_engine.iac.typemap import load_type_map

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "rule_engine" / "iac"
LIMITS = Limits()

_FORBIDDEN_MODULES = frozenset(
    "subprocess socket urllib http requests ftplib smtplib telnetlib ssl asyncio "
    "multiprocessing importlib ctypes pickle marshal shelve os".split()
)
_FORBIDDEN_CALLS = frozenset(
    {"eval", "exec", "compile", "__import__", "load", "unsafe_load", "full_load", "system", "popen"}
)
#: Files allowed to open a path for reading: the one input reader and the type table.
_READERS = {"cloudformation.py": 1, "typemap.py": 1}


def _modules() -> list[Path]:
    return sorted(PACKAGE.glob("*.py"))


def _calls(tree: ast.AST) -> list[ast.Call]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)]


def test_package_imports_nothing_that_can_reach_the_network_or_run_code() -> None:
    offenders = []
    for path in _modules():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            offenders += [
                f"{path.name}: {n}" for n in names if n.split(".")[0] in _FORBIDDEN_MODULES
            ]
    assert offenders == []


def test_package_calls_no_eval_exec_or_unsafe_yaml_loader() -> None:
    offenders = []
    for path in _modules():
        for call in _calls(ast.parse(path.read_text(encoding="utf-8"))):
            fn = call.func
            name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
            owner = getattr(getattr(fn, "value", None), "id", "")
            if name in _FORBIDDEN_CALLS and not (name, owner) in {
                ("load", "json"),
                ("compile", "re"),
            }:
                offenders.append(f"{path.name}:{call.lineno} {owner + '.' if owner else ''}{name}")
    assert offenders == []


def test_only_the_input_reader_and_the_type_table_open_files_for_reading() -> None:
    counts: dict[str, int] = {}
    for path in _modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        reads = [
            c
            for c in _calls(tree)
            if getattr(c.func, "attr", "") in ("open", "read_text", "read_bytes")
        ]
        if reads:
            counts[path.name] = len(reads)
    assert counts == _READERS


def test_ingest_makes_no_subprocess_or_socket_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("ingest must not spawn a process or open a socket")

    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(socket, "socket", boom)
    template = tmp_path / "t.yaml"
    template.write_text("Resources:\n  B:\n    Type: AWS::S3::Bucket\n", encoding="utf-8")
    assert (
        ingest_cli.main(
            ["--from", "cloudformation", "--input", str(template), "--out", str(tmp_path / "o")]
        )
        == 0
    )


def _parse(text: str, limits: Limits = LIMITS) -> None:
    cfn.parse_text(text, "t", limits)


_BOMB = (
    'a: &a ["x","x","x","x","x","x","x","x","x"]\n'
    "b: &b [*a,*a,*a,*a,*a,*a,*a,*a,*a]\n"
    "c: &c [*b,*b,*b,*b,*b,*b,*b,*b,*b]\n"
    "d: &d [*c,*c,*c,*c,*c,*c,*c,*c,*c]\n"
    "e: &e [*d,*d,*d,*d,*d,*d,*d,*d,*d]\n"
    "f: &f [*e,*e,*e,*e,*e,*e,*e,*e,*e]\n"
    "g: &g [*f,*f,*f,*f,*f,*f,*f,*f,*f]\n"
    "Resources: {}\n"
)


def test_yaml_alias_bomb_is_refused_before_it_is_built() -> None:
    with pytest.raises(IngestError, match="alias bomb"):
        _parse(_BOMB)


def test_recursive_alias_is_refused() -> None:
    with pytest.raises(IngestError):
        _parse("a: &a [*a]\nResources: {}\n")


def test_deeply_nested_yaml_is_refused() -> None:
    with pytest.raises(IngestError, match="deeper"):
        _parse("Resources: " + "[" * 80 + "]" * 80 + "\n")


def test_deeply_nested_json_is_refused_without_a_recursion_crash() -> None:
    with pytest.raises(IngestError):
        _parse("{" + '"a":' * 100000 + "1" + "}" * 100000)


def test_duplicate_keys_are_refused() -> None:
    with pytest.raises(IngestError, match="duplicate key"):
        _parse("Resources:\n  A:\n    Type: AWS::S3::Bucket\n  A:\n    Type: AWS::SQS::Queue\n")


def test_python_object_tags_are_not_constructed() -> None:
    with pytest.raises(IngestError):
        _parse('Resources: !!python/object/apply:os.system ["echo owned"]\n')


def test_multi_document_yaml_is_refused() -> None:
    with pytest.raises(IngestError):
        _parse("Resources: {}\n---\nResources: {}\n")


@pytest.mark.parametrize(
    "text",
    [
        "[]",
        "Resources: []",
        "Resources: {}",
        "Resources:\n  A: 1\n",
        "Resources:\n  A: {Type: 3}\n",
    ],
)
def test_malformed_templates_raise_ingest_error(text: str) -> None:
    with pytest.raises(IngestError):
        _parse(text)


def test_bad_logical_id_is_refused() -> None:
    with pytest.raises(IngestError, match="logical id"):
        _parse('Resources:\n  "../x":\n    Type: AWS::S3::Bucket\n')


def test_resource_count_budget(tmp_path: Path) -> None:
    body = "".join(f"  R{i}:\n    Type: AWS::S3::Bucket\n" for i in range(5))
    with pytest.raises(IngestError, match="more than 3 resources"):
        _parse("Resources:\n" + body, Limits(max_resources=3))


def test_file_size_budget_is_checked_before_reading(tmp_path: Path) -> None:
    big = tmp_path / "big.yaml"
    big.write_text("Resources: {}\n" + "# pad\n" * 100, encoding="utf-8")
    with pytest.raises(IngestError, match="--max-bytes"):
        cfn.read_template(big, Limits(max_bytes=100))


def test_symlinks_directories_and_missing_files_are_not_read(tmp_path: Path) -> None:
    real = tmp_path / "real.yaml"
    real.write_text("Resources: {}\n", encoding="utf-8")
    link = tmp_path / "link.yaml"
    link.symlink_to(real)
    for bad in (link, tmp_path, tmp_path / "missing.yaml"):
        with pytest.raises(IngestError):
            cfn.read_template(bad, LIMITS)


def test_the_same_logical_id_in_two_files_is_refused(tmp_path: Path) -> None:
    for name in ("a.yaml", "b.yaml"):
        (tmp_path / name).write_text(
            "Resources:\n  B:\n    Type: AWS::S3::Bucket\n", encoding="utf-8"
        )
    with pytest.raises(IngestError, match="declared in"):
        cfn.parse_files([tmp_path / "a.yaml", tmp_path / "b.yaml"], LIMITS)


def test_ids_that_collapse_to_one_node_id_are_refused(tmp_path: Path) -> None:
    template = tmp_path / "t.yaml"
    template.write_text(
        "Resources:\n  A-b:\n    Type: AWS::S3::Bucket\n  A.b:\n    Type: AWS::S3::Bucket\n",
        encoding="utf-8",
    )
    rc = ingest_cli.main(
        ["--from", "cloudformation", "--input", str(template), "--out", str(tmp_path / "o")]
    )
    assert rc == 2
    assert list((tmp_path / "o").glob("inventory-*")) == []


def test_the_emitter_refuses_a_plan_that_carries_a_secret() -> None:
    leaky = Plan({"x.json": '{"password": "hunter2hunter2"}\n'}, "[]\n", 0, (), 0)
    with pytest.raises(IngestError, match="secret-shaped"):
        _refuse_secrets(leaky)
    leaky_text = Plan({"00-MANIFEST.md": "password=hunter2hunter2\n"}, "[]\n", 0, (), 0)
    with pytest.raises(IngestError, match="secret-shaped"):
        _refuse_secrets(leaky_text)


def test_planted_secrets_in_properties_and_tags_never_reach_the_output(tmp_path: Path) -> None:
    secret = "AKIAIOSFODNN7EXAMPLE"
    template = tmp_path / "t.yaml"
    template.write_text(
        "Resources:\n"
        "  Db:\n"
        "    Type: AWS::RDS::DBInstance\n"
        "    Properties:\n"
        f"      MasterUserPassword: {secret}\n"
        f"      Note: {secret}\n"
        "      Tags:\n"
        "        - Key: DB_PASSWORD\n"
        f"          Value: {secret}\n",
        encoding="utf-8",
    )
    out = tmp_path / "o"
    ingest_cli.main(["--from", "cloudformation", "--input", str(template), "--out", str(out)])
    assert secret not in "".join(
        p.read_text(encoding="utf-8") for p in out.rglob("*") if p.is_file()
    )


def test_existing_output_is_never_overwritten(tmp_path: Path) -> None:
    template = tmp_path / "t.yaml"
    template.write_text("Resources:\n  B:\n    Type: AWS::S3::Bucket\n", encoding="utf-8")
    args = ["--from", "cloudformation", "--input", str(template), "--out", str(tmp_path / "o")]
    assert ingest_cli.main(args) == 0
    assert ingest_cli.main(args) == 2


@pytest.mark.parametrize("flag", ["--boundary-id", "--region"])
@pytest.mark.parametrize("value", ["../x", "a/b", "", " x", "-x"])
def test_unsafe_folder_segments_are_refused(tmp_path: Path, flag: str, value: str) -> None:
    template = tmp_path / "t.yaml"
    template.write_text("Resources:\n  B:\n    Type: AWS::S3::Bucket\n", encoding="utf-8")
    rc = ingest_cli.main(
        [
            "--from",
            "cloudformation",
            "--input",
            str(template),
            "--out",
            str(tmp_path / "o"),
            f"{flag}={value}",
        ]
    )
    assert rc == 2


@pytest.mark.parametrize(
    "row",
    [
        "{role: lb}",
        "{role: lb, domain: x, ignore: true}",
        "{role: nope, domain: x}",
        "{foo: 1}",
        "[]",
    ],
)
def test_malformed_type_table_rows_are_refused(tmp_path: Path, row: str) -> None:
    table = tmp_path / "t.yaml"
    table.write_text(f"aws:\n  X::Y: {row}\n", encoding="utf-8")
    with pytest.raises(IngestError):
        load_type_map("aws", table)
