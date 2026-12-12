"""``rule-engine-draw --type summary`` groups a Snapshot larger than the flow budget.

Before 1.21.0 the summary kept the first 12 resources and silently dropped the
rest. It now draws one node per group (role, else scope, else lane) with a
count and the first members in the label, so every resource is represented.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
from pathlib import Path

from rule_engine import cli as lint_cli
from rule_engine.draw import _FLOW_NODE_BUDGET, _group_label, spec_from_snapshot
from rule_engine.draw_cli import generate

_ROLES = [
    "serverless_fn",
    "object_store",
    "managed_sql",
    "message_queue",
    "lb",
    "cdn",
    "cache",
    "secrets_store",
    "compute_instance",
    "managed_k8s",
    "llm_platform",
    "file_system",
    "dns",
    "waf",
]


def _snapshot(root: Path, per_role: int, roles: list[str] = _ROLES) -> Path:
    folder = root / "inventory-aws-123456789012-us-east-1-2026-09-22_1430"
    folder.mkdir(parents=True)
    (folder / "00-MANIFEST.md").write_text(
        "| Field | Value |\n| --- | --- |\n| provider | aws |\n"
        "| boundary_id | 123456789012 |\n| region_set | us-east-1 |\n",
        encoding="utf-8",
    )
    resources = [
        {"provider": "aws", "resource_type": role, "id": f"{role}-{i}", "name": f"{role}-{i}"}
        for role in roles
        for i in range(per_role)
    ]
    (folder / "all.json").write_text(
        json.dumps({"service": "all", "resources": resources}), encoding="utf-8"
    )
    return folder


def test_every_resource_is_in_exactly_one_group(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, 2)
    spec = spec_from_snapshot(snap, "aws", "summary")
    assert 1 < len(spec.nodes) <= _FLOW_NODE_BUDGET
    labels = dict(spec.node_labels)
    assert set(labels) == {n.id for n in spec.nodes}
    assert sum(int(re.search(r"\((\d+)\)", v).group(1)) for v in labels.values()) == 28  # type: ignore[union-attr]


def test_grouping_is_deterministic(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, 2)
    assert spec_from_snapshot(snap, "aws", "summary") == spec_from_snapshot(snap, "aws", "summary")


def test_summary_within_budget_is_unchanged(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, 1, _ROLES[:6])
    spec = spec_from_snapshot(snap, "aws", "summary")
    assert len(spec.nodes) == 6
    assert not spec.node_labels  # one node per resource, labelled by its id


def test_simple_keeps_first_twelve(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, 2)
    assert len(spec_from_snapshot(snap, "aws", "simple").nodes) == _FLOW_NODE_BUDGET


def test_falls_back_to_coarser_keys_to_fit(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, 1)  # 14 roles > 12: scope, then lane keys
    spec = spec_from_snapshot(snap, "aws", "summary")
    assert len(spec.nodes) <= _FLOW_NODE_BUDGET
    assert sum(int(re.search(r"\((\d+)\)", v).group(1)) for _, v in spec.node_labels) == 14  # type: ignore[union-attr]


def test_group_label_fits_label_rules() -> None:
    label = _group_label("serverless-fn", 12, ["a-very-long-function-name-indeed", "b"])
    assert len(label) <= 40 and len(label.split()) <= 4
    assert _group_label("data", 3, ["x", "y", "z"]) == "data (3)<br>x, y"


def test_relationships_follow_groups(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, 2, _ROLES[:8])
    rels = [
        {"source": "lb-0", "target": "serverless_fn-0"},
        {"source": "lb-1", "target": "serverless_fn-1"},  # parallel: collapses
        {"source": "lb-0", "target": "lb-1"},  # inside one group: dropped
    ]
    spec = spec_from_snapshot(snap, "aws", "summary", rels)
    assert [(e.source, e.target) for e in spec.edges] == [
        ("grp-router-lb", "grp-workers-serverless-fn")
    ]


def test_drawn_pair_lints_without_errors(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path, 2)
    res = generate(snap, "aws", "landscape", tmp_path / "dia", None, export=False)
    summary = Path(res["summary"]["drawio"])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lint_cli.main(["--file", str(summary), "--json"])
    data = json.loads(buf.getvalue())
    findings = (data[0] if isinstance(data, list) else data)["findings"]
    assert not [f for f in findings if f["severity"] in ("ERROR", "CRITICAL")]
    assert "summary-of-unresolved" not in {f["rule"] for f in findings}
    assert "(2)" in summary.read_text(encoding="utf-8")


def test_new_roles_and_untyped_resources_are_grouped_not_dropped(tmp_path: Path) -> None:
    """1.21.0 roles (mediaconvert, polly, ops_agent, appconfig) land in a group.

    Untyped ``external_*`` / ``solution_*`` resources have no role, so
    ``_iter_snapshot_resources`` skips them for every diagram type (the builder
    draws them with an explicit icon); the grouped summary must not change that
    and must not fail on them.
    """
    roles = [*_ROLES, "mediaconvert", "polly", "ops_agent", "appconfig"]
    snap = _snapshot(tmp_path, 1, roles)
    path = snap / "all.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for rtype in ("external_partner", "solution_agent", "solution_code"):
        data["resources"].append(
            {"provider": "aws", "resource_type": rtype, "id": f"{rtype}-0", "name": f"{rtype}-0"}
        )
    path.write_text(json.dumps(data), encoding="utf-8")
    spec = spec_from_snapshot(snap, "aws", "summary")
    assert len(spec.nodes) <= _FLOW_NODE_BUDGET
    labels = " ".join(dict(spec.node_labels).values())
    total = sum(int(m) for m in re.findall(r"\((\d+)\)", labels))
    assert total == len(roles), labels  # untyped ones are not role-bearing
