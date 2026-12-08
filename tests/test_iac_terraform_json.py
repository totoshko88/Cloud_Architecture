"""Golden + behaviour tests for the Terraform JSON ingest (``--from terraform``).

Fixtures are hand-written plan / state documents in the shapes ``terraform show
-json`` and ``terraform.tfstate`` (format 4) use. The expected output of each is
one JSON bundle (``expected/<fixture>.tree.json``: relative path -> text), as for
the CloudFormation goldens. Regenerate after a deliberate change with::

    python tests/test_iac_terraform_json.py --regen
"""

from __future__ import annotations

import contextlib
import io
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from rule_engine import cli as lint_cli
from rule_engine import snapshot_gate
from rule_engine.draw_cli import generate
from rule_engine.iac import cli as ingest_cli
from rule_engine.iac import terraform_json as tf
from rule_engine.iac.limits import IngestError, Limits
from rule_engine.iac.typemap import load_type_map

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "iac" / "terraform"
EXPECTED = FIXTURES / "expected"
NAMES = (
    "tf-1-plan-web-tier.json",
    "tf-2-state-web-tier.json",
    "tf-3-modules.json",
    "tf-4-count-for-each.json",
    "tf-5-secrets.json",
    "tf-6-roles.json",
)
REGION = "us-east-1"
LIMITS = Limits()

#: A curated list of 40 common Terraform AWS resource types (general knowledge of
#: typical stacks, the same kind of list docs/iac-ingest.md quotes; not a corpus
#: measurement).
COMMON_40 = (
    "aws_instance aws_vpc aws_subnet aws_security_group aws_s3_bucket aws_lb "
    "aws_lb_target_group aws_lb_listener aws_db_instance aws_lambda_function aws_iam_role "
    "aws_iam_role_policy_attachment aws_route53_record aws_route53_zone "
    "aws_cloudfront_distribution aws_sqs_queue aws_sns_topic aws_dynamodb_table "
    "aws_eks_cluster aws_eks_node_group aws_elasticache_cluster aws_secretsmanager_secret "
    "aws_efs_file_system aws_wafv2_web_acl aws_autoscaling_group aws_launch_template "
    "aws_route_table aws_route_table_association aws_internet_gateway aws_nat_gateway "
    "aws_eip aws_kms_key aws_cloudwatch_log_group aws_cloudwatch_metric_alarm "
    "aws_ecs_cluster aws_ecs_service aws_ecs_task_definition aws_api_gateway_rest_api "
    "aws_rds_cluster aws_iam_policy"
).split()


def _boundary(name: str) -> str:
    return "tf" + name.split("-")[1] + "-test"


def run_ingest(name: str, out: Path, *extra: str) -> int:
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return ingest_cli.main(
            [
                "--from",
                "terraform",
                "--input",
                str(FIXTURES / name),
                "--out",
                str(out),
                "--boundary-id",
                _boundary(name),
                "--region",
                REGION,
                "--topology",
                *extra,
            ]
        )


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


# --------------------------------------------------------------------------- #
# Goldens and gates
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", NAMES)
def test_ingest_matches_golden_tree(name: str, tmp_path: Path) -> None:
    assert run_ingest(name, tmp_path) == 0
    assert tree(tmp_path) == _json(EXPECTED / f"{name}.tree.json")


@pytest.mark.parametrize("name", NAMES)
def test_snapshot_passes_the_snapshot_gate(name: str, tmp_path: Path) -> None:
    run_ingest(name, tmp_path)
    report = snapshot_gate.check_snapshot(snapshot_dir(tmp_path))
    assert report.ok, [str(f) for f in report.findings]
    assert report.warnings == [], [str(f) for f in report.warnings]


def _blocking(drawio: Path) -> list[dict[str, str]]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lint_cli.main(["--file", str(drawio), "--json"])
    data = json.loads(buf.getvalue())
    report = data[0] if isinstance(data, list) else data
    assert report["eligible_for_publication"] is True, report["findings"]
    return [f for f in report["findings"] if f["severity"] in ("CRITICAL", "ERROR")]


@pytest.mark.parametrize("name", NAMES)
def test_draw_produces_a_publishable_diagram(name: str, tmp_path: Path) -> None:
    run_ingest(name, tmp_path)
    rels = _json(tmp_path / "relationships.json")
    snap = snapshot_dir(tmp_path)
    flat = generate(snap, "aws", "landscape", tmp_path / "dia", rels, export=False)
    assert _blocking(flat["drawio"]) == []
    topo_file = tmp_path / "topology.json"
    if topo_file.exists():
        nested = generate(
            snap,
            "aws",
            "landscape",
            tmp_path / "dia-topo",
            rels,
            export=False,
            topology=_json(topo_file),
        )
        assert _blocking(nested["drawio"]) == []


# --------------------------------------------------------------------------- #
# Plan, state, modules, count / for_each
# --------------------------------------------------------------------------- #


def test_plan_and_state_of_one_stack_agree(tmp_path: Path) -> None:
    run_ingest("tf-1-plan-web-tier.json", tmp_path / "p")
    run_ingest("tf-2-state-web-tier.json", tmp_path / "s")
    expected = {
        ("aws_cloudfront_distribution.cdn", "aws_lb.web", "reference"),
        ("aws_lambda_function.worker", "aws_db_instance.main", "reference"),
        ("aws_lambda_function.worker", "aws_s3_bucket.assets", "reference"),
        ("aws_lb.web", "aws_instance.web", "via-plumbing"),
        ("aws_sqs_queue.jobs", "aws_lambda_function.worker", "via-plumbing"),
    }
    # The plan's configuration references the table; the state's `dependencies` of
    # the worker do not list it, so only the plan draws that edge.
    assert _pairs(tmp_path / "p") == expected | {
        ("aws_lambda_function.worker", "aws_dynamodb_table.sessions", "reference")
    }
    assert _pairs(tmp_path / "s") == expected
    plan_topo = _json(tmp_path / "p" / "topology.json")
    state_topo = _json(tmp_path / "s" / "topology.json")
    assert plan_topo == state_topo
    assert isinstance(plan_topo, dict)
    members = {(m["node"], m["container"]) for m in plan_topo["members"]}
    assert members == {
        ("aws-db-instance-main", "aws_subnet.data"),
        ("aws-instance-web", "aws_subnet.app"),
        ("aws-lb-web", "aws_subnet.app"),
    }


def test_plan_notes_data_sources_and_planned_deletes(tmp_path: Path) -> None:
    run_ingest("tf-1-plan-web-tier.json", tmp_path)
    failures = _failures(tmp_path)
    notes = {(n["address"], n["reason"]) for n in failures["notes"]}
    assert notes == {
        ("aws_s3_bucket.old_logs", "planned-delete"),
        ("data.aws_ami.base", "data-source"),
    }
    reasons = {f["address"]: f["reason"] for f in failures["failures"]}
    assert "aws_dynamodb_table.sessions" not in reasons  # drawn since the dynamodb role
    assert reasons["aws_lb_listener.http"] == "plumbing"
    assert reasons["aws_vpc.main"] == "container"
    assert reasons["aws_iam_role.worker"] == "ignored"


def test_modules_keep_their_path_and_resolve_references_inside_the_module(
    tmp_path: Path,
) -> None:
    run_ingest("tf-3-modules.json", tmp_path)
    assert _pairs(tmp_path) == {
        ("module.app.aws_lb.this", "module.app.aws_autoscaling_group.this", "via-plumbing"),
        (
            "module.app.module.db.aws_secretsmanager_secret.this",
            "module.app.module.db.aws_rds_cluster.this",
            "reference",
        ),
    }
    notes = {(n["address"], n["detail"]) for n in _failures(tmp_path)["notes"]}
    assert notes == {
        ("module.app.aws_autoscaling_group.this", "module.db (module output is not followed)")
    }
    snap = snapshot_dir(tmp_path)
    assert (snap / "resources" / "database-module-app-module-db-aws-rds-cluster-this").is_dir()
    topo = _json(tmp_path / "topology.json")
    assert isinstance(topo, dict)
    assert topo["containers"][0]["parent"] == "module.network.aws_vpc.this"


def test_count_and_for_each_give_stable_indexed_ids(tmp_path: Path) -> None:
    run_ingest("tf-4-count-for-each.json", tmp_path)
    ids = sorted(p.name for p in (snapshot_dir(tmp_path) / "resources").iterdir() if p.is_dir())
    assert ids == [
        "compute-aws-instance-bastion",
        "compute-aws-instance-web-0",
        "compute-aws-instance-web-1",
        "messaging-aws-sqs-queue-q-orders",
        "messaging-aws-sqs-queue-q-refunds",
        "serverless-aws-lambda-function-handler-orders",
        "serverless-module-svc-0-aws-lambda-function-this",
        "serverless-module-svc-1-aws-lambda-function-this",
        "storage-aws-s3-bucket-data-logs-archive",
        "storage-module-svc-0-aws-s3-bucket-this",
        "storage-module-svc-1-aws-s3-bucket-this",
    ]
    # An indexed reference names one instance; module instances stay apart.
    assert _pairs(tmp_path) == {
        ('aws_lambda_function.handler["orders"]', 'aws_sqs_queue.q["orders"]', "reference"),
        (
            "module.svc[0].aws_lambda_function.this",
            "module.svc[0].aws_s3_bucket.this",
            "reference",
        ),
        (
            "module.svc[1].aws_lambda_function.this",
            "module.svc[1].aws_s3_bucket.this",
            "reference",
        ),
    }
    topo = _json(tmp_path / "topology.json")
    assert isinstance(topo, dict)
    assert {(m["node"], m["container"]) for m in topo["members"]} == {
        ("aws-instance-bastion", "aws_subnet.private[1]"),
        ("aws-instance-web-0", "aws_subnet.private[0]"),
        ("aws-instance-web-1", "aws_subnet.private[0]"),
    }


def test_input_order_of_instances_does_not_change_the_output(tmp_path: Path) -> None:
    doc = _json(FIXTURES / "tf-4-count-for-each.json")
    assert isinstance(doc, dict)
    doc["planned_values"]["root_module"]["resources"].reverse()
    doc["planned_values"]["root_module"]["child_modules"].reverse()
    reordered = tmp_path / "tf-4-count-for-each.json"
    reordered.write_text(json.dumps(doc), encoding="utf-8")
    run_ingest("tf-4-count-for-each.json", tmp_path / "a")
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        ingest_cli.main(
            [
                "--from",
                "terraform",
                "--input",
                str(reordered),
                "--out",
                str(tmp_path / "b"),
                "--boundary-id",
                _boundary("tf-4"),
                "--region",
                REGION,
                "--topology",
            ]
        )
    assert tree(tmp_path / "a") == tree(tmp_path / "b")


# --------------------------------------------------------------------------- #
# Secrets
# --------------------------------------------------------------------------- #


def test_no_secret_from_state_reaches_any_output_file(tmp_path: Path) -> None:
    assert run_ingest("tf-5-secrets.json", tmp_path) == 0
    blob = "".join(tree(tmp_path).values())
    assert "LeakCanary" not in blob
    assert "eyJhbGci" not in blob
    assert "AKIAIOSFODNN7EXAMPLE" not in blob
    assert '"DB_PASSWORD": "[REDACTED]"' in blob
    assert '"team": "payments"' in blob


def test_plan_secrets_and_variables_never_reach_the_output(tmp_path: Path) -> None:
    run_ingest("tf-1-plan-web-tier.json", tmp_path / "p")
    run_ingest("tf-2-state-web-tier.json", tmp_path / "s")
    run_ingest("tf-3-modules.json", tmp_path / "m")
    blob = "".join(tree(tmp_path).values())
    for secret in (
        "Plan-Db-Password-Secret-42",
        "Plan-Variable-Secret-Value-77",
        "State-Db-Password-Secret-55",
        "State-Output-Secret-Value-13",
        "State-User-Data-Secret-99",
        "Module-Master-Password-Secret-31",
        "10.0.0.0/16",
        "postgres",
    ):
        assert secret not in blob, secret


def test_sensitive_attributes_do_not_change_the_digest() -> None:
    doc = _json(FIXTURES / "tf-2-state-web-tier.json")
    assert isinstance(doc, dict)
    before, _ = tf.graph_from_document(doc)
    db = next(r for r in doc["resources"] if r["type"] == "aws_db_instance")
    db["instances"][0]["attributes"]["password"] = "a-different-password-value"
    after, _ = tf.graph_from_document(doc)
    assert [r.config_digest for r in before] == [r.config_digest for r in after]


# --------------------------------------------------------------------------- #
# Coverage of the type table
# --------------------------------------------------------------------------- #


def test_unmapped_types_are_reported_never_drawn(tmp_path: Path) -> None:
    run_ingest("tf-5-secrets.json", tmp_path)
    reasons = {f["address"]: f["reason"] for f in _failures(tmp_path)["failures"]}
    assert reasons == {
        "aws_iam_access_key.ci": "unmapped",
        "aws_secretsmanager_secret_version.api": "ignored",
        "random_password.db": "unmapped",
    }
    text = "".join(
        p.read_text(encoding="utf-8")
        for p in snapshot_dir(tmp_path).glob("*.json")
        if p.name != "failures.json"
    )
    assert "aws_iam_access_key" not in text and "random_password" not in text


@pytest.mark.parametrize("name", NAMES)
def test_every_managed_instance_is_drawn_or_reported_exactly_once(
    name: str, tmp_path: Path
) -> None:
    run_ingest(name, tmp_path)
    graph = tf.parse_files([FIXTURES / name], LIMITS)
    snap = snapshot_dir(tmp_path)
    drawn = [
        r["id"]
        for f in sorted(snap.glob("*.json"))
        if f.name != "failures.json"
        for r in _json(f)["resources"]  # type: ignore[index]
    ]
    reported = [f["address"] for f in _failures(tmp_path)["failures"]]
    assert sorted(drawn + reported) == sorted(r.address for r in graph.resources)
    assert not set(drawn) & set(reported)


def test_common_terraform_types_are_handled() -> None:
    rows = load_type_map("aws")
    assert len(COMMON_40) == 40
    drawn = [t for t in COMMON_40 if t in rows and rows[t].kind == "role"]
    handled = [t for t in COMMON_40 if t in rows]
    assert len(drawn) == 21, drawn
    # Phase 6 added dynamodb, sns, api_gateway and ecs roles: every type of the list
    # now has a row (the task definition is plumbing, not a node).
    assert sorted(set(COMMON_40) - set(handled)) == []
    assert len(handled) == 40


# --------------------------------------------------------------------------- #
# Parsing edge cases and safety
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("doc", "message"),
    [
        ([], "not a JSON object"),
        ({"resource": {"aws_s3_bucket": {}}}, "HCL JSON"),
        ({"version": 3, "resources": []}, "version 3"),
        ({"foo": 1}, "not a Terraform"),
        ({"version": 4, "resources": {}}, "not a list"),
        (
            {
                "version": 4,
                "resources": [
                    {
                        "mode": "managed",
                        "type": "aws_s3_bucket",
                        "name": "a",
                        "instances": [{"index_key": 1.5}],
                    }
                ],
            },
            "unsupported instance index",
        ),
        (
            {
                "planned_values": {
                    "root_module": {
                        "resources": [
                            {"address": "aws_s3_bucket.a\n", "type": "aws_s3_bucket", "name": "a"}
                        ]
                    }
                }
            },
            "control characters",
        ),
        (
            {
                "planned_values": {
                    "root_module": {
                        "resources": [
                            {"address": "aws_s3_bucket.a", "type": "aws_s3_bucket", "name": "a"},
                            {"address": "aws_s3_bucket.a", "type": "aws_s3_bucket", "name": "a"},
                        ]
                    }
                }
            },
            "appears twice",
        ),
    ],
)
def test_malformed_documents_raise_ingest_error(doc: object, message: str) -> None:
    with pytest.raises(IngestError, match=message):
        tf.graph_from_document(doc)


def test_the_same_address_in_two_files_is_refused(tmp_path: Path) -> None:
    for name in ("a.json", "b.json"):
        (tmp_path / name).write_text(
            (FIXTURES / "tf-2-state-web-tier.json").read_text(encoding="utf-8"), encoding="utf-8"
        )
    with pytest.raises(IngestError, match="declared in"):
        tf.parse_files([tmp_path / "b.json", tmp_path / "a.json"], LIMITS)


def test_resource_count_budget() -> None:
    with pytest.raises(IngestError, match="more than 3 resources"):
        tf.parse_files([FIXTURES / "tf-4-count-for-each.json"], Limits(max_resources=3))


def test_deep_json_is_refused() -> None:
    with pytest.raises(IngestError):
        tf.load_json_document("[" * 100 + "]" * 100, LIMITS)


@pytest.mark.parametrize(
    ("address", "stripped"),
    [
        ("aws_s3_bucket.a", "aws_s3_bucket.a"),
        ("aws_s3_bucket.a[0]", "aws_s3_bucket.a"),
        ('module.m["x"].aws_s3_bucket.a["k]\\"z"]', "module.m.aws_s3_bucket.a"),
    ],
)
def test_strip_indexes(address: str, stripped: str) -> None:
    assert tf.strip_indexes(address) == stripped


def test_index_suffix_matches_terraform_spelling() -> None:
    assert tf.index_suffix(None) == ""
    assert tf.index_suffix(2) == "[2]"
    assert tf.index_suffix("a b") == '["a b"]'
    with pytest.raises(IngestError):
        tf.index_suffix(True)


def test_ingest_makes_no_subprocess_or_socket_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("ingest must not spawn a process or open a socket")

    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(socket, "socket", boom)
    for name in NAMES:
        assert run_ingest(name, tmp_path / name) == 0


def test_default_boundary_is_terraform(tmp_path: Path) -> None:
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        rc = ingest_cli.main(
            ["--from", "terraform", "--input", str(FIXTURES / NAMES[0]), "--out", str(tmp_path)]
        )
    assert rc == 0
    assert snapshot_dir(tmp_path).name == "inventory-aws-terraform-unspecified-2026-01-01_0000"
    manifest = (snapshot_dir(tmp_path) / "00-MANIFEST.md").read_text(encoding="utf-8")
    assert "Terraform plan or state JSON" in manifest


def test_strict_types_exits_2_on_an_unmapped_terraform_type(tmp_path: Path) -> None:
    assert run_ingest("tf-5-secrets.json", tmp_path / "a", "--strict-types") == 2
    assert run_ingest("tf-4-count-for-each.json", tmp_path / "b", "--strict-types") == 0


def _regen() -> None:  # pragma: no cover - maintenance helper
    import tempfile

    for name in NAMES:
        with tempfile.TemporaryDirectory() as tmp:
            run_ingest(name, Path(tmp))
            EXPECTED.mkdir(exist_ok=True)
            payload = json.dumps(tree(Path(tmp)), indent=2, sort_keys=True) + "\n"
            (EXPECTED / f"{name}.tree.json").write_text(payload, encoding="utf-8")


if __name__ == "__main__":  # pragma: no cover
    if "--regen" in sys.argv:
        _regen()
