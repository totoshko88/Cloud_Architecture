"""Golden + behaviour tests for the ARM JSON (compiled Bicep) ingest (``--from bicep``).

Fixtures are hand-written ARM templates in the shapes ``bicep build`` writes: the
classic array form and the symbolic-name form (``languageVersion`` 2.0). The
expected output of each is one JSON bundle (``expected/<fixture>.tree.json``:
relative path -> text). Regenerate after a deliberate change with::

    python tests/test_iac_bicep_arm.py --regen
"""

from __future__ import annotations

import contextlib
import io
import json
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from rule_engine import cli as lint_cli
from rule_engine import snapshot_gate
from rule_engine.constants import RESOURCE_TYPES
from rule_engine.draw_cli import generate
from rule_engine.iac import bicep_arm
from rule_engine.iac import cli as ingest_cli
from rule_engine.iac.limits import IngestError, Limits
from rule_engine.iac.typemap import load_type_map
from rule_engine.normalizer import resolve_resource_type

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "iac" / "bicep"
EXPECTED = FIXTURES / "expected"
NAMES = (
    "bicep-1-web-tier.json",
    "bicep-2-symbolic.json",
    "bicep-3-nested-deployment.json",
    "bicep-4-copy-condition.json",
    "bicep-5-secrets.json",
)
REGION = "westeurope"
LIMITS = Limits()
CANARIES = (
    "Plain-Canary-Zx91",
    "Canary-SecureString-7741",
    "Canary-SecureObject-5530",
    "Canary-Variable-3318",
    "Canary-TagPassword-1102",
    "Canary-TagInline-9921",
    "Canary-Literal-Password-6602",
    "Canary-ConnString-4417",
    "Canary-Sas-2290",
    "Canary-ClientSecret-8870",
    "Canary-ApiKey-1357",
    "Canary-Nested-Secret-5521",
    "Canary-KvSecretValue-0042",
)

#: A curated list of 40 common Azure ARM resource types (general knowledge of
#: typical Bicep stacks; not a corpus measurement).
COMMON_40 = (
    "Microsoft.Compute/virtualMachines Microsoft.Compute/virtualMachineScaleSets "
    "Microsoft.Network/virtualNetworks "
    "Microsoft.Network/virtualNetworks/subnets Microsoft.Network/networkSecurityGroups "
    "Microsoft.Network/networkInterfaces Microsoft.Network/publicIPAddresses "
    "Microsoft.Network/loadBalancers Microsoft.Network/applicationGateways "
    "Microsoft.Network/routeTables Microsoft.Network/natGateways "
    "Microsoft.Network/privateEndpoints Microsoft.Network/dnsZones "
    "Microsoft.Network/privateDnsZones Microsoft.Network/azureFirewalls "
    "Microsoft.Network/bastionHosts Microsoft.Network/virtualNetworkGateways "
    "Microsoft.Storage/storageAccounts Microsoft.Sql/servers Microsoft.Sql/servers/databases "
    "Microsoft.DBforPostgreSQL/flexibleServers Microsoft.DBforMySQL/flexibleServers "
    "Microsoft.DocumentDB/databaseAccounts Microsoft.Web/sites Microsoft.Web/serverfarms "
    "Microsoft.ContainerService/managedClusters Microsoft.ContainerRegistry/registries "
    "Microsoft.KeyVault/vaults Microsoft.Cache/redis Microsoft.ServiceBus/namespaces "
    "Microsoft.EventHub/namespaces Microsoft.CognitiveServices/accounts Microsoft.Cdn/profiles "
    "Microsoft.OperationalInsights/workspaces Microsoft.Insights/components "
    "Microsoft.ManagedIdentity/userAssignedIdentities Microsoft.Authorization/roleAssignments "
    "Microsoft.Resources/deployments Microsoft.ApiManagement/service Microsoft.App/containerApps"
).split()


def _boundary(name: str) -> str:
    return "bicep" + name.split("-")[1] + "-test"


def _main(*argv: str) -> int:
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return ingest_cli.main(list(argv))


def run_ingest(name: str, out: Path, *extra: str, source: str = "bicep") -> int:
    return _main(
        "--from", source, "--input", str(FIXTURES / name), "--out", str(out),
        "--boundary-id", _boundary(name), "--region", REGION, "--topology", *extra,
    )  # fmt: skip


def tree(out: Path) -> dict[str, str]:
    return {
        p.relative_to(out).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(out.rglob("*"))
        if p.is_file()
    }


def snapshot_dir(out: Path) -> Path:
    (found,) = sorted(out.glob("inventory-*"))
    return found


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _failures(out: Path) -> dict[str, list[dict[str, str]]]:
    data = _json(snapshot_dir(out) / "failures.json")
    assert isinstance(data, dict)
    return data


def _pairs(out: Path) -> set[tuple[str, str, str]]:
    return {(r["source"], r["target"], r["kind"]) for r in _json(out / "relationships.json")}


def _notes(out: Path) -> set[tuple[str, str, str]]:
    return {(n["address"], n["reason"], n["detail"]) for n in _failures(out)["notes"]}


def _reasons(out: Path) -> dict[str, str]:
    return {f["address"]: f["reason"] for f in _failures(out)["failures"]}


def _write(tmp: Path, doc: object, name: str = "t.json") -> Path:
    path = tmp / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _ingest_doc(tmp: Path, doc: object, *extra: str) -> Path:
    out = tmp / "out"
    code = _main("--from", "bicep", "--input", str(_write(tmp, doc)), "--out", str(out), *extra)
    assert code == 0
    return out


def _template(resources: object, **extra: object) -> dict[str, Any]:
    schema = "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#"
    return {"$schema": schema, "contentVersion": "1.0.0.0", "resources": resources, **extra}


def _resource_ids(out: Path) -> list[str]:
    return sorted(p.parent.name for p in (snapshot_dir(out) / "resources").glob("*/resource.json"))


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


def _draw(out: Path, tag: str, topology: object = None) -> Path:
    rels = _json(out / "relationships.json")
    snap = snapshot_dir(out)
    return generate(snap, "azure", "landscape", out / tag, rels, export=False, topology=topology)[
        "drawio"
    ]


@pytest.mark.parametrize("name", NAMES)
def test_draw_produces_a_publishable_diagram(name: str, tmp_path: Path) -> None:
    run_ingest(name, tmp_path)
    assert _blocking(_draw(tmp_path, "dia")) == []


def test_topology_with_only_a_virtual_network_draws_cleanly(tmp_path: Path) -> None:
    doc = _template(
        [
            {"type": "Microsoft.Network/virtualNetworks", "name": "v"},
            {
                "type": "Microsoft.Compute/virtualMachines",
                "name": "vm",
                "dependsOn": ["[resourceId('Microsoft.Network/virtualNetworks', 'v')]"],
            },
        ]
    )
    out = _ingest_doc(tmp_path, doc, "--topology")
    topo = _json(out / "topology.json")
    assert [c["kind"] for c in topo["containers"]] == ["vpc"]
    assert _blocking(_draw(out, "dia-topo", topo)) == []


@pytest.mark.xfail(
    strict=True,
    reason="engine limit, not ingest: the azure `subnet` container style (shape=label;image=...) "
    "is read as a node by geometric-containment when `rule-engine-draw --topology` nests it",
)
@pytest.mark.parametrize("name", NAMES[:2])
def test_topology_with_subnets_drawn_for_azure(name: str, tmp_path: Path) -> None:
    run_ingest(name, tmp_path)
    assert _blocking(_draw(tmp_path, "dia-topo", _json(tmp_path / "topology.json"))) == []


# --------------------------------------------------------------------------- #
# Shapes: classic, symbolic-name, nested, copy, condition
# --------------------------------------------------------------------------- #


def test_the_snapshot_is_azure(tmp_path: Path) -> None:
    run_ingest("bicep-1-web-tier.json", tmp_path)
    snap = snapshot_dir(tmp_path)
    assert snap.name.startswith("inventory-azure-bicep1-test-westeurope-")
    doc = _json(snap / "compute.json")
    assert {r["provider"] for r in doc["resources"]} == {"azure"}
    assert "provider | azure" in (snap / "00-MANIFEST.md").read_text(encoding="utf-8")


def test_classic_template_edges_roles_and_topology(tmp_path: Path) -> None:
    run_ingest("bicep-1-web-tier.json", tmp_path)
    assert _pairs(tmp_path) == {
        ("sites/func-worker", "servers/sql-main", "reference"),
        ("sites/func-worker", "storageAccounts/stassets001", "reference"),
    }
    assert "serverless-sites-func-worker" in _resource_ids(tmp_path)  # kind functionapp
    reasons = _reasons(tmp_path)
    assert reasons["sites/app-portal"] == "unmapped"  # a plain web app has no role
    assert reasons["databaseAccounts/cosmos-main"] == "unmapped"
    assert reasons["networkInterfaces/nic-web"] == "ignored"
    assert reasons["servers/sql-main/databases/appdb"] == "ignored"
    topo = _json(tmp_path / "topology.json")
    vnet = "virtualNetworks/vnet-main"
    assert {(c["id"], c["parent"]) for c in topo["containers"]} == {
        (vnet, None),
        (f"{vnet}/subnets/app", vnet),
        (f"{vnet}/subnets/data", vnet),
    }
    # The VM reaches its subnet through its NIC; the AKS cluster and the LB reference one directly.
    assert {(m["node"], m["container"]) for m in topo["members"]} == {
        ("loadbalancers-lb-web", f"{vnet}/subnets/data"),
        ("managedclusters-aks-main", f"{vnet}/subnets/app"),
        ("virtualmachines-vm-web", f"{vnet}/subnets/app"),
    }


def test_symbolic_name_template(tmp_path: Path) -> None:
    run_ingest("bicep-2-symbolic.json", tmp_path)
    assert _pairs(tmp_path) == {("func", "kv", "reference")}
    assert len(_resource_ids(tmp_path)) == 6
    reasons = _reasons(tmp_path)
    assert reasons["speech"] == "unmapped"  # kind SpeechServices is not an LLM platform
    assert reasons["vnet"] == "container" and reasons["nic"] == "ignored"
    topo = _json(tmp_path / "topology.json")
    # `[format('{0}/{1}', 'vnet-sym', 'app')]` is literal, so the NIC's resourceId() resolves.
    assert {(m["node"], m["container"]) for m in topo["members"]} == {
        ("vm", "subnetApp"),
        ("mystery", "subnetApp"),
    }
    notes = _notes(tmp_path)
    assert ("oldStore", "existing-resource", "referenced, not deployed here") in notes
    unresolved = {d for a, r, d in notes if a == "mystery" and r == "unresolved-reference"}
    assert unresolved == {
        "reference with an argument that is not a known symbolic name",
        "dependsOn entry matches no single resource in this template",
    }
    assert not any(a == "nic" for a, _r, _d in notes)


def test_nested_inline_deployment_is_expanded_and_linked_one_is_not(tmp_path: Path) -> None:
    run_ingest("bicep-3-nested-deployment.json", tmp_path)
    inner = "deployments/inline-module"
    assert _pairs(tmp_path) == {
        (f"{inner}/virtualMachines/vm-inner", f"{inner}/redis/redis-inner", "reference")
    }
    assert _reasons(tmp_path) == {"deployments/linked-module": "opaque-nested-stack"}
    assert {(a, r) for a, r, _d in _notes(tmp_path)} == {
        (inner, "nested-deployment"),
        ("deployments/linked-module", "linked-template"),
    }
    assert "never-fetched" not in "".join(tree(tmp_path).values())


def test_copy_loop_is_one_node_and_condition_is_a_note(tmp_path: Path) -> None:
    run_ingest("bicep-4-copy-condition.json", tmp_path)
    notes = {(a, r) for a, r, _d in _notes(tmp_path)}
    assert notes == {("stores", "copy-loop"), ("vms", "copy-loop"), ("cache", "conditional")}
    assert _pairs(tmp_path) == {("cache", "vms", "reference"), ("vms", "stores", "reference")}
    assert len(_resource_ids(tmp_path)) == 3


def test_arm_is_an_alias_of_bicep(tmp_path: Path) -> None:
    run_ingest("bicep-1-web-tier.json", tmp_path / "a")
    run_ingest("bicep-1-web-tier.json", tmp_path / "b", source="arm")
    assert tree(tmp_path / "a") == tree(tmp_path / "b")


def test_nested_child_resources_get_ids(tmp_path: Path) -> None:
    share = {"type": "shares", "name": "data"}
    files = {"type": "fileServices", "name": "default", "resources": [share]}
    doc = _template(
        [{"type": "Microsoft.Storage/storageAccounts", "name": "st1", "resources": [files]}]
    )
    out = _ingest_doc(tmp_path, doc)
    ids = _resource_ids(out)
    assert "storage-storageaccounts-st1-fileservices-default-shares-data" in ids
    assert "storage-storageaccounts-st1" in ids


def test_type_names_match_case_insensitively(tmp_path: Path) -> None:
    doc = _template([{"type": "microsoft.storage/STORAGEACCOUNTS", "name": "st1"}])
    out = _ingest_doc(tmp_path, doc)
    native = _json(snapshot_dir(out) / "storage.json")["resources"][0]["native_type"]
    assert native == "Microsoft.Storage/storageAccounts"


def test_duplicate_ids_get_a_suffix_and_a_note(tmp_path: Path) -> None:
    doc = _template(
        [
            {"type": "Microsoft.Cache/redis", "name": "r"},
            {"type": "Microsoft.Cache/redis", "name": "r", "condition": "[false()]"},
        ]
    )
    out = _ingest_doc(tmp_path, doc)
    assert ("redis/r#2", "duplicate-id") in {(a, r) for a, r, _d in _notes(out)}


# --------------------------------------------------------------------------- #
# Secrets
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", NAMES)
def test_no_canary_reaches_any_output_file(name: str, tmp_path: Path) -> None:
    run_ingest(name, tmp_path)
    blob = "".join(tree(tmp_path).values())
    for canary in CANARIES:
        assert canary not in blob, canary
    assert "AccountKey=" not in blob and "Password=" not in blob


def test_secret_fixture_keeps_only_safe_literal_tags(tmp_path: Path) -> None:
    run_ingest("bicep-5-secrets.json", tmp_path)
    blob = "".join(tree(tmp_path).values())
    assert '"owner": "data"' in blob
    assert "[REDACTED]" in blob  # the secret-named tag key is redacted, never its value


def _digest(props: dict[str, Any], **params: Any) -> str:
    doc = _template(
        [{"type": "Microsoft.Sql/servers", "name": "s", "properties": props}], parameters=params
    )
    found, _ = bicep_arm.graph_from_template(doc, LIMITS)
    return found[0].config_digest


def test_secret_keys_and_secure_parameters_do_not_change_the_digest() -> None:
    base = {"administratorLogin": "a"}
    plain = _digest(base)
    assert plain == _digest({**base, "administratorLoginPassword": "x", "sasToken": "y"})
    assert plain == _digest({**base, "connectionString": "z"})
    assert plain == _digest({**base, "p": "[parameters('pw')]"}, pw={"type": "securestring"})
    assert plain != _digest({**base, "p": "[parameters('pw')]"}, pw={"type": "string"})


def test_expression_text_never_reaches_a_note(tmp_path: Path) -> None:
    props = {"v": "[listKeys(variables('Canary-Expr-4411'), '2023-01-01').k]"}
    doc = _template(
        [{"type": "Microsoft.Storage/storageAccounts", "name": "s", "properties": props}]
    )
    out = _ingest_doc(tmp_path, doc)
    assert "Canary-Expr-4411" not in "".join(tree(out).values())


# --------------------------------------------------------------------------- #
# Expressions are scanned, never evaluated
# --------------------------------------------------------------------------- #


def test_expression_calls_finds_nested_calls_and_skips_strings() -> None:
    calls = bicep_arm.expression_calls("[reference(resourceId('Microsoft.Sql/servers', 'a(b')).x]")
    assert [c[0] for c in calls] == ["reference", "resourceId"]
    assert calls[1][1] == ["'Microsoft.Sql/servers'", "'a(b'"]
    assert bicep_arm.expression_calls("plain text resourceId('x')") == []
    assert bicep_arm.expression_calls("[[resourceId('x')]") == []


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("[format('{0}/{1}', 'a', 'b')]", "a/b"),
        ("[concat('a', '-', 'b')]", "a-b"),
        ("[format('{0}/{1}', 'a')]", None),
        ("[format('{0}', parameters('x'))]", None),
        ("[concat('a', parameters('x'))]", None),
        ("[toLower('A')]", None),
        ("[format('{0}', concat('a','b'))]", None),
        ("plain", None),
    ],
)
def test_static_text_is_literal_substitution_only(expr: str, expected: str | None) -> None:
    assert bicep_arm.static_text(expr) == expected


def test_unresolved_expressions_become_notes_not_edges(tmp_path: Path) -> None:
    doc = _template(
        [
            {"type": "Microsoft.Cache/redis", "name": "r"},
            {
                "type": "Microsoft.Compute/virtualMachines",
                "name": "vm",
                "dependsOn": [
                    "[resourceId('Microsoft.Cache/redis', parameters('n'))]",
                    "[resourceId('Microsoft.Cache/redis', 'other')]",
                    "[subscriptionResourceId('Microsoft.Cache/redis', 'r')]",
                ],
                "properties": {"a": "[concat(variables('v'), 'r')]"},
            },
        ]
    )
    out = _ingest_doc(tmp_path, doc)
    assert _pairs(out) == set()
    details = {d for a, _r, d in _notes(out) if a == "virtualMachines/vm"}
    assert details == {
        "resourceId with non-literal arguments",
        "resourceId of Microsoft.Cache/redis matches no resource here",
    }


def test_literal_resource_id_makes_an_edge(tmp_path: Path) -> None:
    doc = _template(
        [
            {"type": "Microsoft.Cache/redis", "name": "r"},
            {
                "type": "Microsoft.Compute/virtualMachines",
                "name": "vm",
                "dependsOn": ["[resourceId('Microsoft.Cache/redis', 'r')]"],
            },
        ]
    )
    out = _ingest_doc(tmp_path, doc)
    assert _pairs(out) == {("virtualMachines/vm", "redis/r", "reference")}


# --------------------------------------------------------------------------- #
# Refusals and budgets
# --------------------------------------------------------------------------- #


def _ingest_error(tmp: Path, path: Path, *extra: str) -> str:
    err = io.StringIO()
    argv = ["--from", "bicep", "--input", str(path), "--out", str(tmp / "o"), *extra]
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        code = ingest_cli.main(argv)
    assert code == 2
    assert not (tmp / "o").exists() or not list((tmp / "o").iterdir())
    return err.getvalue()


def test_bicep_source_is_refused_with_the_build_command(tmp_path: Path) -> None:
    src = tmp_path / "main.bicep"
    src.write_text("resource st 'Microsoft.Storage/storageAccounts@2023-01-01' = {}\n")
    assert "bicep build main.bicep" in _ingest_error(tmp_path, src)


def test_non_json_text_is_refused_with_a_hint(tmp_path: Path) -> None:
    src = tmp_path / "main.json"
    src.write_text("targetScope = 'subscription'\n")
    assert "bicep build" in _ingest_error(tmp_path, src)


@pytest.mark.parametrize(
    ("doc", "message"),
    [
        ([], "not a JSON object"),
        ({"foo": 1}, "not an ARM template"),
        ({"$schema": "https://x/deploymentParameters.json#", "parameters": {}}, "parameters file"),
        ({"contentVersion": "1.0.0.0", "resources": 3}, "neither an object nor an array"),
        ({"contentVersion": "1.0.0.0", "resources": [3]}, "not an object"),
        ({"contentVersion": "1.0.0.0", "resources": [{"name": "x"}]}, "no string type"),
    ],
)
def test_malformed_documents_are_refused(tmp_path: Path, doc: object, message: str) -> None:
    assert message in _ingest_error(tmp_path, _write(tmp_path, doc))


def test_provider_conflict_is_refused(tmp_path: Path) -> None:
    path = FIXTURES / NAMES[0]
    assert "--provider aws is refused" in _ingest_error(tmp_path, path, "--provider", "aws")


def test_aws_sources_refuse_the_azure_provider(tmp_path: Path) -> None:
    err = io.StringIO()
    argv = [
        "--from",
        "cloudformation",
        "--input",
        "x",
        "--out",
        str(tmp_path),
        "--provider",
        "azure",
    ]
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        code = ingest_cli.main(argv)
    assert code == 2 and "refused" in err.getvalue()


def test_strict_types_exits_2_on_an_unmapped_type(tmp_path: Path) -> None:
    code = _main(
        "--from", "bicep", "--input", str(FIXTURES / NAMES[0]), "--out", str(tmp_path / "o"),
        "--strict-types",
    )  # fmt: skip
    assert code == 2


def test_all_unmapped_writes_nothing(tmp_path: Path) -> None:
    doc = _template([{"type": "Microsoft.DocumentDB/databaseAccounts", "name": "c"}])
    assert "nothing to write" in _ingest_error(tmp_path, _write(tmp_path, doc))


def test_resource_and_depth_budgets() -> None:
    many = _template([{"type": "Microsoft.Cache/redis", "name": f"r{i}"} for i in range(6)])
    with pytest.raises(IngestError, match="more than 5 resources"):
        bicep_arm.graph_from_template(many, Limits(max_resources=5))
    inner: dict[str, Any] = _template([{"type": "Microsoft.Cache/redis", "name": "x"}])
    for i in range(10):
        deployment = {
            "type": "Microsoft.Resources/deployments",
            "name": f"d{i}",
            "properties": {"template": inner},
        }
        inner = _template([deployment])
    with pytest.raises(IngestError, match="deeper than"):
        bicep_arm.graph_from_template(inner, LIMITS)


def test_input_size_and_symlinks_are_refused(tmp_path: Path) -> None:
    big = _write(tmp_path, _template([]), "big.json")
    assert "larger than" in _ingest_error(tmp_path, big, "--max-bytes", "10")
    link = tmp_path / "link.json"
    link.symlink_to(FIXTURES / NAMES[0])
    assert "symbolic links" in _ingest_error(tmp_path, link)


def test_ingest_makes_no_subprocess_or_socket_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("ingest must not spawn a process or open a socket")

    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(socket, "socket", boom)
    assert run_ingest(NAMES[2], tmp_path) == 0  # includes a templateLink, never fetched


# --------------------------------------------------------------------------- #
# Determinism, table
# --------------------------------------------------------------------------- #


def test_input_order_of_resources_does_not_change_the_output(tmp_path: Path) -> None:
    doc = _json(FIXTURES / NAMES[0])
    doc["resources"].reverse()
    reordered = tmp_path / NAMES[0]
    reordered.write_text(json.dumps(doc), encoding="utf-8")
    run_ingest(NAMES[0], tmp_path / "a")
    _main(
        "--from", "bicep", "--input", str(reordered), "--out", str(tmp_path / "b"),
        "--boundary-id", _boundary(NAMES[0]), "--region", REGION, "--topology",
    )  # fmt: skip
    assert tree(tmp_path / "a") == tree(tmp_path / "b")


def test_every_azure_row_is_a_known_role_and_agrees_with_the_terminology() -> None:
    rows = load_type_map("azure")
    assert len(rows) >= 50
    for native, row in rows.items():
        if row.kind != "role":
            continue
        assert row.role in RESOURCE_TYPES, native
        resolved = resolve_resource_type(native.split(":")[0], "azure")
        assert resolved in (None, row.role), (native, resolved, row.role)


def test_common_azure_types_are_handled() -> None:
    rows = load_type_map("azure")
    assert len(COMMON_40) == 40
    drawn = [t for t in COMMON_40 if t in rows and rows[t].kind == "role"]
    unhandled = sorted(t for t in COMMON_40 if t not in rows)
    assert len(drawn) == COMMON_DRAWN, drawn
    assert unhandled == COMMON_UNHANDLED


#: Of the 40 above: drawn with a role, and left without a row (reported as unmapped).
COMMON_DRAWN = 15
COMMON_UNHANDLED = [
    "Microsoft.ApiManagement/service",
    "Microsoft.App/containerApps",
    "Microsoft.CognitiveServices/accounts",  # only its openai / aiservices kinds have a role
    "Microsoft.ContainerRegistry/registries",
    "Microsoft.DocumentDB/databaseAccounts",
    "Microsoft.EventHub/namespaces",
    "Microsoft.Network/azureFirewalls",
    "Microsoft.Network/bastionHosts",
    "Microsoft.Network/virtualNetworkGateways",
    "Microsoft.Web/sites",
]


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
