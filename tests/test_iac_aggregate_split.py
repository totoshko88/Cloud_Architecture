"""IaC phase 7: ``--aggregate`` and ``--split`` for large inputs.

Both flags are opt-in: without them the output is what it always was (the ingest
golden trees and ``regen_examples.py --check`` prove the bytes). The large input is
built here from a small seed so the repository carries no big fixture.
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rule_engine.draw_cli import generate
from rule_engine.iac import cli as ingest_cli
from rule_engine.iac.aggregate import natural_key

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "iac" / "cloudformation"


def template(vpcs: int, web: int, extra: int = 0, link: bool = True) -> dict[str, Any]:
    """``vpcs`` VPCs, each with a subnet, ``web`` instances, a queue, a bucket, a function.

    The function sits in the subnet and uses the queue and the bucket, so the whole
    group belongs to one VPC. ``link`` makes every instance use the queue as well
    (an edge each; too many edges on one face for ``layout()``, so draw tests pass
    ``link=False``).
    """
    res: dict[str, Any] = {}
    for v in range(vpcs):
        res[f"Vpc{v}"] = {"Type": "AWS::EC2::VPC", "Properties": {"CidrBlock": "10.0.0.0/16"}}
        res[f"Sub{v}"] = {
            "Type": "AWS::EC2::Subnet",
            "Properties": {"VpcId": {"Ref": f"Vpc{v}"}, "CidrBlock": "10.0.1.0/24"},
        }
        res[f"Queue{v}"] = {"Type": "AWS::SQS::Queue"}
        res[f"Bucket{v}"] = {"Type": "AWS::S3::Bucket"}
        res[f"Fn{v}"] = {
            "Type": "AWS::Lambda::Function",
            "Properties": {
                "VpcConfig": {"SubnetIds": [{"Ref": f"Sub{v}"}]},
                "Environment": {
                    "Variables": {"Q": {"Ref": f"Queue{v}"}, "B": {"Ref": f"Bucket{v}"}}
                },
            },
        }
        for i in range(web + extra * (v == 0)):
            props: dict[str, Any] = {"SubnetId": {"Ref": f"Sub{v}"}}
            if link:
                props["UserData"] = {"Fn::Sub": "q=${Queue" + str(v) + "}"}
            res[f"Web{v}x{i}"] = {"Type": "AWS::EC2::Instance", "Properties": props}
    return {"AWSTemplateFormatVersion": "2010-09-09", "Resources": res}


def ingest(tmp: Path, doc: dict[str, Any], *extra: str) -> tuple[int, Path]:
    tmp.mkdir(parents=True, exist_ok=True)
    src = tmp / "t.json"
    src.write_text(json.dumps(doc), encoding="utf-8")
    out = tmp / "out"
    argv = ["--from", "cloudformation", "--input", str(src), "--out", str(out)]
    argv += ["--region", "us-east-1", *extra]
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        code = ingest_cli.main(argv)
    return code, out


def snapshot_of(root: Path) -> Path:
    (found,) = sorted(root.glob("inventory-*"))
    return found


def drawn_ids(snap: Path) -> list[str]:
    ids = []
    for f in sorted(snap.glob("resources/*/resource.json")):
        ids.append(json.loads(f.read_text(encoding="utf-8"))["id"])
    return ids


def failures(snap: Path) -> dict[str, Any]:
    data = json.loads((snap / "failures.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def aggregated(snap: Path) -> dict[str, str]:
    notes = failures(snap)["notes"]
    return {n["address"]: n["detail"] for n in notes if n["reason"] == "aggregated"}


def test_natural_key_orders_indexes_numerically() -> None:
    names = ["web[10]", "web[2]", "web[1]"]
    assert sorted(names, key=natural_key) == ["web[1]", "web[2]", "web[10]"]


def test_flags_are_off_by_default(tmp_path: Path) -> None:
    code, out = ingest(tmp_path, template(1, 5))
    assert code == 0
    assert len(drawn_ids(snapshot_of(out))) == 5 + 3  # instances, queue, bucket, function
    assert not (out / "parts").exists()
    assert not (out / "split-index.json").exists()


def test_aggregate_collapses_and_lists_members(tmp_path: Path) -> None:
    code, out = ingest(tmp_path, template(1, 12), "--aggregate")
    assert code == 0
    snap = snapshot_of(out)
    ids = drawn_ids(snap)
    node = next(i for i in ids if i.endswith(" x12"))
    members = aggregated(snap)
    assert len(members) == 12
    assert set(members.values()) == {f"member of {node}"}
    assert len(ids) == 4  # the aggregate, queue, bucket, function
    rels = json.loads((out / "relationships.json").read_text(encoding="utf-8"))
    assert any(r["source"] == node for r in rels)


def test_aggregate_label_uses_the_index_range(tmp_path: Path) -> None:
    doc = {
        "Resources": {
            "S": {"Type": "AWS::SQS::Queue"},
            **{
                f"A{i}": {"Type": "AWS::EC2::Instance", "Properties": {"Q": {"Ref": "S"}}}
                for i in range(4)
            },
        }
    }
    _, out = ingest(tmp_path, doc, "--aggregate")
    assert "A0 x4" in drawn_ids(snapshot_of(out))


def test_aggregate_terraform_indexes_are_a_range(tmp_path: Path) -> None:
    plan = {
        "format_version": "1.2",
        "planned_values": {
            "root_module": {
                "resources": [
                    {
                        "address": f"aws_instance.web[{i}]",
                        "mode": "managed",
                        "type": "aws_instance",
                        "name": "web",
                        "index": i,
                        "values": {},
                    }
                    for i in range(12)
                ]
            }
        },
    }
    src = tmp_path / "plan.json"
    src.write_text(json.dumps(plan), encoding="utf-8")
    argv = ["--from", "terraform", "--input", str(src), "--out", str(tmp_path / "o"), "--aggregate"]
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        assert ingest_cli.main(argv) == 0
    assert drawn_ids(snapshot_of(tmp_path / "o")) == ["aws_instance.web[0..11] x12"]


def test_aggregate_min_keeps_small_groups(tmp_path: Path) -> None:
    _, out = ingest(tmp_path, template(1, 3), "--aggregate", "--aggregate-min", "4")
    assert not aggregated(snapshot_of(out))
    _, out2 = ingest(tmp_path / "b", template(1, 3), "--aggregate")
    assert len(aggregated(snapshot_of(out2))) == 3


def test_aggregate_min_below_two_is_refused(tmp_path: Path) -> None:
    code, _ = ingest(tmp_path, template(1, 3), "--aggregate", "--aggregate-min", "1")
    assert code == 2


def test_different_neighbours_do_not_merge(tmp_path: Path) -> None:
    doc = template(2, 4)
    _, out = ingest(tmp_path, doc, "--aggregate")
    members = aggregated(snapshot_of(out))
    assert len(members) == 8
    assert len(set(members.values())) == 2  # one aggregate per subnet


def test_split_auto_is_a_noop_under_the_cap(tmp_path: Path) -> None:
    code, out = ingest(tmp_path, template(2, 5), "--split", "auto")
    assert code == 0
    assert not (out / "parts").exists()
    assert len(list(out.glob("inventory-*"))) == 1


def test_split_auto_over_the_cap_writes_parts_summary_index(tmp_path: Path) -> None:
    code, out = ingest(tmp_path, template(2, 30, link=False), "--split", "auto", "--topology")
    assert code == 0
    index = json.loads((out / "split-index.json").read_text(encoding="utf-8"))
    assert index["mode"] == "vpc"
    assert [p["group"] for p in index["parts"]] == ["Vpc0", "Vpc1"]
    assert [p["path"] for p in index["parts"]] == ["parts/vpc0", "parts/vpc1"]
    for part in index["parts"]:
        snap = snapshot_of(out / part["path"])
        assert len(drawn_ids(snap)) == part["drawn"] == 33
        assert (out / part["path"] / "topology.json").exists()
    summary = snapshot_of(out / "summary")
    assert len(drawn_ids(summary)) == 8
    assert not (out / "relationships.json").exists()


def test_split_parts_draw_as_landscapes(tmp_path: Path) -> None:
    _, out = ingest(tmp_path, template(2, 30, link=False), "--split", "vpc")
    for name in ("parts/vpc0", "parts/vpc1", "summary"):
        rels = json.loads((out / name / "relationships.json").read_text(encoding="utf-8"))
        spec = generate(
            snapshot_of(out / name), "aws", "landscape", tmp_path / "d" / name, rels, export=False
        )
        assert spec is not None


def test_whole_template_still_needs_a_split(tmp_path: Path) -> None:
    code, out = ingest(tmp_path, template(2, 30))
    assert code == 0
    rels = json.loads((out / "relationships.json").read_text(encoding="utf-8"))
    from rule_engine.draw import SnapshotSplitRequired

    with pytest.raises(SnapshotSplitRequired):
        generate(snapshot_of(out), "aws", "landscape", tmp_path / "dd", rels, export=False)


def test_split_module_mode_for_terraform_addresses(tmp_path: Path) -> None:
    resources = []
    for m in ("a", "b"):
        for i in range(3):
            resources.append(
                {
                    "address": f"module.{m}.aws_instance.w[{i}]",
                    "mode": "managed",
                    "type": "aws_instance",
                    "name": "w",
                    "index": i,
                    "values": {"tags": {}},
                }
            )
        resources.append(
            {
                "address": f"module.{m}.aws_sqs_queue.q",
                "mode": "managed",
                "type": "aws_sqs_queue",
                "name": "q",
                "values": {},
            }
        )
    plan = {
        "format_version": "1.2",
        "planned_values": {
            "root_module": {
                "child_modules": [
                    {
                        "address": f"module.{m}",
                        "resources": [r for r in resources if f"module.{m}." in r["address"]],
                    }
                    for m in ("a", "b")
                ]
            }
        },
    }
    src = tmp_path / "plan.json"
    src.write_text(json.dumps(plan), encoding="utf-8")
    argv = [
        "--from",
        "terraform",
        "--input",
        str(src),
        "--out",
        str(tmp_path / "o"),
        "--split",
        "module",
    ]
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        assert ingest_cli.main(argv) == 0
    index = json.loads((tmp_path / "o" / "split-index.json").read_text(encoding="utf-8"))
    assert index["mode"] == "module"
    assert [p["group"] for p in index["parts"]] == ["module.a", "module.b"]


def test_split_vpc_without_network_is_refused(tmp_path: Path) -> None:
    doc = {"Resources": {"Q": {"Type": "AWS::SQS::Queue"}, "B": {"Type": "AWS::S3::Bucket"}}}
    code, _ = ingest(tmp_path, doc, "--split", "vpc")
    assert code == 2


def test_split_refuses_to_overwrite(tmp_path: Path) -> None:
    _, out = ingest(tmp_path, template(2, 3), "--split", "vpc")
    code, _ = ingest(tmp_path, template(2, 3), "--split", "vpc")
    assert code == 2
    assert (out / "split-index.json").exists()


def test_aggregate_then_split_fits_the_cap(tmp_path: Path) -> None:
    code, out = ingest(tmp_path, template(2, 30), "--aggregate", "--split", "auto")
    assert code == 0
    # 66 nodes aggregate to 8: under the cap, so auto writes the one Snapshot.
    assert not (out / "parts").exists()
    assert len(drawn_ids(snapshot_of(out))) == 8


@settings(max_examples=25, deadline=None)
@given(
    vpcs=st.integers(1, 3),
    web=st.integers(1, 7),
    extra=st.integers(0, 3),
    flags=st.sampled_from([(), ("--aggregate",), ("--aggregate", "--aggregate-min", "2")]),
    split=st.sampled_from([(), ("--split", "vpc")]),
)
def test_every_resource_appears_exactly_once(
    tmp_path_factory: pytest.TempPathFactory,
    vpcs: int,
    web: int,
    extra: int,
    flags: tuple[str, ...],
    split: tuple[str, ...],
) -> None:
    if split and vpcs < 2:
        split = ()
    tmp = tmp_path_factory.mktemp("c")
    doc = template(vpcs, web, extra)
    code, out = ingest(tmp, doc, *flags, *split)
    assert code == 0
    roots = sorted((out / "parts").iterdir()) if split else [out]
    seen: list[str] = []
    for root in roots:
        snap = snapshot_of(root)
        members = aggregated(snap)
        fails = [f["address"] for f in failures(snap)["failures"]]
        seen += [i for i in drawn_ids(snap) if i in doc["Resources"]]
        seen += list(members) + fails
    assert sorted(seen) == sorted(doc["Resources"])
