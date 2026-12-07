"""IaC phase 2: ``rule-engine-ingest --topology`` and ``rule-engine-draw --topology``.

The flag is opt-in on both sides: without it the output is the flat account box
it always was (the ingest golden trees and ``regen_examples.py --check`` prove
the bytes; ``test_no_topology_is_flat`` and ``test_no_flag_writes_no_topology``
pin the contract here).
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rule_engine import cli as lint_cli
from rule_engine.draw import DrawError, spec_from_snapshot
from rule_engine.draw_cli import build_drawio, generate
from rule_engine.iac import cli as ingest_cli
from rule_engine.layout import layout

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "iac" / "cloudformation"
TOPO = "cfn-5-topology.yaml"


def ingest(name: str, out: Path, *extra: str) -> int:
    argv = ["--from", "cloudformation", "--input", str(FIXTURES / name), "--out", str(out)]
    argv += ["--region", "us-east-1", *extra]
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return ingest_cli.main(argv)


@pytest.fixture
def ingested(tmp_path: Path) -> Path:
    assert ingest(TOPO, tmp_path, "--topology") == 0
    return tmp_path


def snapshot(out: Path) -> Path:
    (found,) = sorted(out.glob("inventory-*"))
    return found


def load(out: Path, name: str) -> object:
    return json.loads((out / name).read_text(encoding="utf-8"))


def test_ingest_topology_contents(ingested: Path) -> None:
    topo = load(ingested, "topology.json")
    assert isinstance(topo, dict)
    parents = {c["id"]: c["parent"] for c in topo["containers"]}
    assert parents == {"Vpc": None, "PublicSubnet": "Vpc", "PrivateSubnet": "Vpc"}
    members = {m["node"]: m["container"] for m in topo["members"]}
    # The database is placed through its DB subnet group; the CDN, bucket, queue
    # and function reference no subnet and are not members of any container.
    assert members == {
        "appserver": "PrivateSubnet",
        "database": "PrivateSubnet",
        "loadbalancer": "PublicSubnet",
    }


def test_no_flag_writes_no_topology(tmp_path: Path) -> None:
    assert ingest(TOPO, tmp_path) == 0
    assert not (tmp_path / "topology.json").exists()


def test_template_without_vpc_writes_no_topology(tmp_path: Path) -> None:
    assert ingest("cfn-3-unmapped.yaml", tmp_path, "--topology") == 0
    assert not (tmp_path / "topology.json").exists()


def test_ingest_topology_is_reproducible(tmp_path: Path) -> None:
    ingest(TOPO, tmp_path / "a", "--topology")
    ingest(TOPO, tmp_path / "b", "--topology")
    assert (tmp_path / "a" / "topology.json").read_bytes() == (
        tmp_path / "b" / "topology.json"
    ).read_bytes()


def test_no_topology_is_flat(ingested: Path) -> None:
    rels = load(ingested, "relationships.json")
    flat = spec_from_snapshot(snapshot(ingested), "aws", "landscape", rels)
    assert [c.id for c in flat.containers] == ["boundary-account"]
    assert flat.container_captions == ()
    assert all(n.container is None and n.band is None for n in flat.nodes)


def test_topology_nests_containers_and_nodes(ingested: Path) -> None:
    rels, topo = load(ingested, "relationships.json"), load(ingested, "topology.json")
    spec = spec_from_snapshot(snapshot(ingested), "aws", "landscape", rels, topo)
    kinds = {c.id: (c.kind, c.parent) for c in spec.containers}
    assert kinds["topo-region"] == ("region", "boundary-account")
    assert kinds["topo-vpc"] == ("vpc", "topo-region")
    assert kinds["topo-privatesubnet"] == ("subnet", "topo-vpc")
    by_id = {n.id: n for n in spec.nodes}
    assert by_id["database"].container == "topo-privatesubnet"
    assert by_id["loadbalancer"].container == "topo-publicsubnet"
    # Regional services stay outside the VPC; the CDN is the account-level edge band.
    assert by_id["assetsbucket"].container == "topo-region"
    assert by_id["worker"].container == "topo-region"
    assert by_id["distribution"].band == "account-north"
    assert dict(spec.container_captions)["topo-vpc"] == "vpc Vpc"
    placed = layout(spec, strict=False)
    vpc, subnet = placed.containers["topo-vpc"], placed.containers["topo-privatesubnet"]
    assert vpc.x < subnet.x and subnet.x + subnet.w < vpc.x + vpc.w
    assert vpc.y < subnet.y and subnet.y + subnet.h < vpc.y + vpc.h


def test_drawn_topology_diagram_is_publishable(ingested: Path, tmp_path: Path) -> None:
    stem = tmp_path / "d" / "topo"
    generate(
        snapshot(ingested),
        "aws",
        "landscape",
        stem,
        load(ingested, "relationships.json"),  # type: ignore[arg-type]
        export=False,
        topology=load(ingested, "topology.json"),  # type: ignore[arg-type]
    )
    text = stem.with_name("topo.drawio").read_text(encoding="utf-8")
    assert "vpc Vpc" in text and "subnet PrivateSubnet" in text
    with contextlib.redirect_stdout(io.StringIO()):
        # Warnings (the fixture has no protocols, a stale review date) do not block.
        assert (
            lint_cli.main(["--file", str(stem.with_name("topo.drawio")), "--fail-on", "error"]) == 0
        )


def test_build_is_deterministic(ingested: Path) -> None:
    args = (snapshot(ingested), "aws", "landscape", "t", load(ingested, "relationships.json"))
    topo = load(ingested, "topology.json")
    assert build_drawio(*args, topology=topo) == build_drawio(*args, topology=topo)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"containers": [{"id": "v", "kind": "region", "parent": None}]},
        {"containers": [{"id": "v", "kind": "vpc", "parent": "x"}]},
        {"containers": [{"id": "s", "kind": "subnet", "parent": "nope"}]},
        {"containers": [{"id": "v", "kind": "vpc", "parent": None}] * 2},
        {
            "containers": [{"id": "v", "kind": "vpc", "parent": None}],
            "members": [{"node": "a", "container": "z"}],
        },
    ],
)
def test_bad_topology_is_a_draw_error(ingested: Path, bad: dict) -> None:
    with pytest.raises(DrawError):
        spec_from_snapshot(snapshot(ingested), "aws", "landscape", None, bad)


def test_topology_refused_for_context(ingested: Path) -> None:
    with pytest.raises(DrawError, match="not supported"):
        spec_from_snapshot(snapshot(ingested), "aws", "context", None, {"containers": []})


@pytest.fixture(scope="module")
def shared_out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("topo")
    assert ingest(TOPO, out, "--topology") == 0
    return out


@given(st.data())
def test_every_node_lands_in_a_declared_container(shared_out: Path, data: st.DataObject) -> None:
    """Whatever the membership, each node's container exists and no node is lost."""
    topo = load(shared_out, "topology.json")
    assert isinstance(topo, dict)
    ids = [c["id"] for c in topo["containers"]]
    nodes = ["appserver", "database", "loadbalancer", "worker", "assetsbucket", "distribution"]
    picks = data.draw(st.lists(st.tuples(st.sampled_from(nodes), st.sampled_from(ids))))
    topo = {**topo, "members": [{"node": n, "container": c} for n, c in picks]}
    spec = spec_from_snapshot(snapshot(shared_out), "aws", "landscape", None, topo)
    declared = {c.id for c in spec.containers}
    assert {n.id for n in spec.nodes} == {*nodes, "jobqueue"}
    for n in spec.nodes:
        assert n.container is None or n.container in declared
    slots = [(n.lane, n.slot) for n in spec.nodes]
    assert len(slots) == len(set(slots))
    homes = {n.container for n in spec.nodes}
    parents = {c.parent for c in spec.containers}
    for c in spec.containers:  # an emitted box is empty-free: someone lives in it or below it
        assert c.kind in ("account", "region") or c.id in homes or c.id in parents


def test_empty_containers_are_dropped(ingested: Path) -> None:
    """A VPC or subnet that holds no drawn node is not emitted (the engine rejects it)."""
    topo = {
        "containers": [
            {"id": "V", "kind": "vpc", "parent": None},
            {"id": "S", "kind": "subnet", "parent": "V"},
            {"id": "Empty", "kind": "vpc", "parent": None},
        ],
        "members": [{"node": "database", "container": "S"}],
    }
    spec = spec_from_snapshot(snapshot(ingested), "aws", "landscape", None, topo)
    assert {c.id for c in spec.containers} == {
        "boundary-account",
        "topo-region",
        "topo-v",
        "topo-s",
    }
    layout(spec, strict=False)


def test_topology_with_no_member_is_flat(ingested: Path) -> None:
    topo = {"containers": [{"id": "V", "kind": "vpc", "parent": None}], "members": []}
    spec = spec_from_snapshot(snapshot(ingested), "aws", "landscape", None, topo)
    assert [c.id for c in spec.containers] == ["boundary-account"]
    assert all(n.container is None and n.band is None for n in spec.nodes)
