"""Write the inventory Snapshot folder (and ``relationships.json``) from a graph.

Everything is built in memory first, checked with the shared secret detector and
only then written, so a run that aborts leaves nothing behind. Output is
byte-deterministic: sorted keys, sorted lists, a fixed folder stamp, no clock and
no host data.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from rule_engine import secret_safety
from rule_engine.iac.arm_manifest import arm_manifest
from rule_engine.iac.edges import derive_edges
from rule_engine.iac.limits import IngestError
from rule_engine.iac.model import Diagnostic, IacEdge, IacGraph, IacResource
from rule_engine.iac.typemap import TypeRow
from rule_engine.schema import validate_resource

#: Default folder stamp: IaC input has no collection time, so a fixed constant is
#: used instead of the wall clock (``--stamp`` overrides it).
DEFAULT_STAMP = "2026-01-01_0000"
_STAMP_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})_(\d{2})(\d{2})$")
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_NOT_DRAWN_REASON = {
    "plumbing": "plumbing",
    "ignore": "ignored",
    "container": "container",
    "opaque": "opaque-nested-stack",
}
_REASON_DETAIL = {
    "unmapped": "no role in mappings/iac-types.yaml; not drawn",
    "ignored": "identity/control/attachment resource; never a node",
    "plumbing": "joined into edges between the drawn resources it connects",
    "container": "network container; not drawn until topology support lands",
    "opaque-nested-stack": "nested stack is not fetched or expanded",
}
_MANIFEST_NAME = "00-MANIFEST.md"


@dataclass(frozen=True)
class Plan:
    """Everything one run will write, built in memory."""

    files: dict[str, str]
    relationships: str
    drawn: int
    not_drawn: tuple[Diagnostic, ...]
    edges: int
    #: Text of ``topology.json`` (``--topology`` and at least one VPC), else ``None``.
    topology: str | None = None


@dataclass(frozen=True)
class EmitResult:
    """What a run wrote."""

    snapshot_dir: Path
    relationships_path: Path
    plan: Plan
    topology_path: Path | None = None


def check_stamp(stamp: str) -> str:
    """Return ``stamp`` if it is a valid ``YYYY-MM-DD_HHMM``; raise otherwise."""
    m = _STAMP_RE.match(stamp)
    if not m:
        raise IngestError(f"--stamp {stamp!r} is not YYYY-MM-DD_HHMM")
    try:
        date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError as exc:
        raise IngestError(f"--stamp {stamp!r}: {exc}") from exc
    if int(m[4]) > 23 or int(m[5]) > 59:
        raise IngestError(f"--stamp {stamp!r} is not a valid UTC HHMM")
    return stamp


def check_segment(value: str, flag: str) -> str:
    """A folder-name segment: letters, digits, ``_ . -`` and no leading separator."""
    if not _SAFE_SEGMENT_RE.match(value):
        raise IngestError(f"{flag} {value!r} must match {_SAFE_SEGMENT_RE.pattern}")
    return value


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower() or "node"


def classify(
    graph: IacGraph, rows: dict[str, TypeRow]
) -> tuple[list[IacResource], list[Diagnostic]]:
    """Split resources into drawn ones and the not-drawn report (with reasons)."""
    drawn: list[IacResource] = []
    skipped: list[Diagnostic] = []
    for res in graph.resources:
        row = rows.get(res.native_type)
        if row is not None and row.kind == "role":
            drawn.append(res)
            continue
        reason = _NOT_DRAWN_REASON.get(row.kind, "unmapped") if row else "unmapped"
        skipped.append(Diagnostic(res.address, res.native_type, reason, _REASON_DETAIL[reason]))
    return drawn, skipped


def _resource_doc(
    res: IacResource, row: TypeRow, boundary: str, region: str, provider: str = "aws"
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "boundary": boundary,
        "config_digest": res.config_digest,
        "id": res.address,
        "name": res.address,
        "native_type": res.native_type,
        "provider": provider,
        "region": region,
        "resource_type": row.role,
        "tags": dict(res.tags),
    }
    validate_resource(doc)
    return doc


def _dump(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _manifest(
    boundary: str, region: str, stamp: str, file_count: int, drawn: int, source: str
) -> str:
    if source == "terraform":
        return _terraform_manifest(boundary, region, stamp, file_count, drawn)
    if source == "bicep":
        return arm_manifest(boundary, region, stamp, file_count, drawn)
    day = date(int(stamp[:4]), int(stamp[5:7]), int(stamp[8:10]))
    review = day + timedelta(days=180)
    return f"""---
id: aws-{boundary}-manifest-{stamp}
title: IaC ingest Manifest {boundary}
kb_namespace: cloud-architecture
section: inventory-snapshots
category: manifest
status: draft
updated: {day.isoformat()}
owner: platform-engineering
author: rule-engine-ingest
next_review_date: {review.isoformat()}
tags:
  - aws
  - inventory
  - snapshot
  - iac
related_docs: []
---

# IaC ingest Manifest {boundary}

## Overview

This Manifest is the root record of an inventory Snapshot that was produced by a static read of CloudFormation template text, not by enumerating a live account. Nothing was fetched and no provider API was called, so no provider state was read or changed. The Snapshot holds {drawn} resource(s) that map to a diagram role. Every other template resource is listed with its reason in failures.json instead of being dropped. The resource metadata is limited to the logical id, the declared type, literal tags and a digest of the properties, and no property value is copied into any file, so secret values never reach the Snapshot.

## Main Content

The seven mandatory Manifest fields are recorded below. The resources come from template declarations only, so their ids are the logical ids from the template and not physical cloud ids. The folder stamp is a fixed value unless it was set on the command line, because a template has no collection time.

| Field | Value |
| --- | --- |
| provider | aws |
| boundary_id | {boundary} |
| region_set | {region} |
| caller_identity | iac-ingest (static parse, no credentials) |
| tool_versions | rule-engine-ingest static parser, no external tool |
| file_count | {file_count} |
| delta_instructions | Re-run the ingest on the new template and compare by logical id |

## Troubleshooting

If rule-engine-check-snapshot reports a file count warning, re-run the ingest instead of editing this file, because the count is computed from the files written. A resource that is missing from the diagram is listed in failures.json with the reason it was not drawn: unmapped means the type has no row in mappings/iac-types.yaml, ignored and plumbing mean the resource is never a node, and container means network grouping that is not drawn yet. A template with a Transform is not expanded. A Condition on a resource means it may not exist in a given deployment. If the ingest refuses a template, the message names the limit that was exceeded or the unsafe construct that was found.

## See Also

The inventory-standards document defines the Snapshot folder name, the Manifest fields and the per-domain files. The diagram generator reads this folder through rule-engine-draw, and the relationships.json file written next to the Snapshot folder supplies the edges. The iac-types mapping file lists which template types are drawn, collapsed into edges, ignored or reported. The iac-ingest guide in the docs folder explains the safety rules of the static parser, the budgets that bound the input size, and the known limits of this first version, including the flat account box without VPC or subnet containers and the lack of SAM, Terraform and Bicep support.
"""


def _terraform_manifest(boundary: str, region: str, stamp: str, file_count: int, drawn: int) -> str:
    day = date(int(stamp[:4]), int(stamp[5:7]), int(stamp[8:10]))
    review = day + timedelta(days=180)
    return f"""---
id: aws-{boundary}-manifest-{stamp}
title: IaC ingest Manifest {boundary}
kb_namespace: cloud-architecture
section: inventory-snapshots
category: manifest
status: draft
updated: {day.isoformat()}
owner: platform-engineering
author: rule-engine-ingest
next_review_date: {review.isoformat()}
tags:
  - aws
  - inventory
  - snapshot
  - iac
  - terraform
related_docs: []
---

# IaC ingest Manifest {boundary}

## Overview

This Manifest is the root record of an inventory Snapshot that was produced by a static read of Terraform plan or state JSON, not by enumerating a live account. No terraform binary, provider plugin or module download was used, nothing was fetched and no provider API was called, so no provider state was read or changed. The Snapshot holds {drawn} resource instance(s) that map to a diagram role. Every other managed resource instance is listed with its reason in failures.json instead of being dropped. The metadata is limited to the resource address, the declared type, literal tags and a digest of the attributes, and no attribute value is copied into any file, so sensitive values never reach the Snapshot.

## Main Content

The seven mandatory Manifest fields are recorded below. The resources come from the plan or state document only, so their ids are Terraform resource addresses, including the module path and the count or for_each index, and not physical cloud ids. The folder stamp is a fixed value unless it was set on the command line, because the document carries no collection time that is used here.

| Field | Value |
| --- | --- |
| provider | aws |
| boundary_id | {boundary} |
| region_set | {region} |
| caller_identity | iac-ingest (static parse, no credentials) |
| tool_versions | rule-engine-ingest static parser, no external tool |
| file_count | {file_count} |
| delta_instructions | Re-run the ingest on a new plan or state and compare by resource address |

## Troubleshooting

If rule-engine-check-snapshot reports a file count warning, re-run the ingest instead of editing this file, because the count is computed from the files written. A resource that is missing from the diagram is listed in failures.json with the reason it was not drawn: unmapped means the type has no row in mappings/iac-types.yaml, ignored and plumbing mean the resource is never a node, and container means network grouping. Data sources and resources a plan deletes are notes, not resources. A reference to a module output or a variable is not followed and is noted. If the ingest refuses a document, the message names the limit that was exceeded or the shape that was not recognised.

## See Also

The inventory-standards document defines the Snapshot folder name, the Manifest fields and the per-domain files. The diagram generator reads this folder through rule-engine-draw, and the relationships.json file written next to the Snapshot folder supplies the edges, taken from configuration references, state dependencies and known link attributes such as vpc_id and subnet_id. The iac-types mapping file lists which Terraform types are drawn, collapsed into edges, ignored or reported. The iac-ingest guide in the docs folder explains the safety rules of the static parser, the budgets that bound the input size, and the known limits, including that HCL source files are not read in this version.
"""


def _failures_doc(skipped: list[Diagnostic], notes: tuple[Diagnostic, ...]) -> dict[str, Any]:
    def entry(d: Diagnostic) -> dict[str, str]:
        return {
            "address": d.address,
            "detail": d.detail,
            "native_type": d.native_type,
            "reason": d.reason,
        }

    return {
        "failures": [entry(d) for d in sorted(skipped, key=lambda d: (d.address, d.reason))],
        "notes": [entry(d) for d in sorted(notes, key=lambda d: (d.address, d.reason, d.detail))],
    }


#: Text label per edge kind. A non-numeric label is used on purpose: rule-engine-draw
#: turns a missing label into a numbered marker but writes no Flow list for it, and
#: a numbered marker without a Flow list is a ``flow-legend`` ERROR.
_EDGE_LABEL = {"reference": "uses", "via-plumbing": "routes to", "event": "triggers"}


def _relationships(edges: tuple[IacEdge, ...]) -> list[dict[str, str]]:
    return [
        {
            "kind": e.kind,
            "label": _EDGE_LABEL.get(e.kind, e.kind),
            "source": e.source,
            "target": e.target,
        }
        for e in edges
    ]


def _first_ref(res: IacResource, kind_of: dict[str, str], kind: str) -> str | None:
    """The first (sorted) referenced container of ``kind``, else ``None``."""
    return next((r for r in res.refs if kind_of.get(r) == kind), None)


def _via_subnet(
    res: IacResource, by_addr: dict[str, IacResource], kept: dict[str, str], skip: set[str]
) -> str | None:
    """A subnet reached through one referenced resource (a DB subnet group, a launch template)."""
    for ref in res.refs:
        mid = by_addr.get(ref)
        if mid is not None and ref not in kept and ref not in skip:
            found = _first_ref(mid, kept, "subnet")
            if found is not None:
                return found
    return None


def build_topology(
    graph: IacGraph, rows: dict[str, TypeRow], drawn: list[IacResource]
) -> str | None:
    """``topology.json`` text: VPC / subnet containers plus which drawn node sits in which.

    A subnet's parent is the VPC it references (a subnet with none is left out).
    A drawn resource belongs to the first subnet it references (directly or through
    one resource that is not drawn, such as a DB subnet group), else the first VPC it references. Several subnets (a load balancer) pick the first by logical id: the
    diagram nests a node once. ``None`` when the template declares no VPC.
    """
    kind_of = {
        r.address: rows[r.native_type].container
        for r in graph.resources
        if r.native_type in rows and rows[r.native_type].kind == "container"
    }
    by_addr = {r.address: r for r in graph.resources}
    containers: list[dict[str, Any]] = []
    for addr in sorted(kind_of):
        parent = _first_ref(by_addr[addr], kind_of, "vpc")
        if kind_of[addr] == "vpc":
            containers.append({"id": addr, "kind": "vpc", "label": addr, "parent": None})
        elif kind_of[addr] == "subnet" and parent is not None:
            containers.append({"id": addr, "kind": "subnet", "label": addr, "parent": parent})
    if not any(c["kind"] == "vpc" for c in containers):
        return None
    kept = {c["id"]: c["kind"] for c in containers}
    members: list[dict[str, str]] = []
    drawn_ids = {r.address for r in drawn}
    for res in drawn:
        home = _first_ref(res, kept, "subnet") or _via_subnet(res, by_addr, kept, drawn_ids)
        home = home or _first_ref(res, kept, "vpc")
        if home is not None:
            members.append({"container": home, "node": _slug(res.address)})
    return _dump({"containers": containers, "members": members})


def _check_node_ids(drawn: list[IacResource]) -> None:
    slugs: dict[str, str] = {}
    for res in drawn:
        slug = _slug(res.address)
        if slug in slugs:
            raise IngestError(
                f"logical ids {slugs[slug]!r} and {res.address!r} collapse to the same "
                f"node id {slug!r}"
            )
        slugs[slug] = res.address


def build_plan(
    graph: IacGraph,
    rows: dict[str, TypeRow],
    boundary: str,
    region: str,
    stamp: str,
    topology: bool = False,
    source: str = "cloudformation",
    provider: str = "aws",
) -> Plan:
    """All Snapshot files as ``{relative path: text}`` plus the relationships text."""
    drawn, skipped = classify(graph, rows)
    if not drawn:
        raise IngestError(
            f"none of the {len(graph.resources)} resource(s) maps to a diagram role; "
            "nothing to write (see mappings/iac-types.yaml)"
        )
    _check_node_ids(drawn)
    domains: dict[str, list[dict[str, Any]]] = {}
    files: dict[str, str] = {}
    for res in drawn:
        row = rows[res.native_type]
        doc = _resource_doc(res, row, boundary, region, provider)
        domains.setdefault(row.domain, []).append(doc)
        files[f"resources/{row.domain}-{_slug(res.address)}/resource.json"] = _dump(doc)
    for domain, docs in domains.items():
        files[f"{domain}.json"] = _dump({"resources": docs, "service": domain})
    files["failures.json"] = _dump(_failures_doc(skipped, graph.notes))
    files[_MANIFEST_NAME] = _manifest(boundary, region, stamp, len(files) + 1, len(drawn), source)
    edges = derive_edges({r.address: r for r in graph.resources}, rows)
    topo = build_topology(graph, rows, drawn) if topology else None
    return Plan(files, _dump(_relationships(edges)), len(drawn), tuple(skipped), len(edges), topo)


def _refuse_secrets(plan: Plan) -> None:
    extra = {"relationships.json": plan.relationships}
    if plan.topology is not None:
        extra["topology.json"] = plan.topology
    for name, text in sorted({**plan.files, **extra}.items()):
        if name.endswith(".json"):
            hits = secret_safety.find_secrets(json.loads(text))
        else:
            hits = secret_safety.scan_text(text)
        if hits:
            raise IngestError(f"refusing to write {name}: secret-shaped content detected")


def write_snapshot(
    graph: IacGraph,
    rows: dict[str, TypeRow],
    out_dir: Path,
    boundary: str,
    region: str,
    stamp: str,
    topology: bool = False,
    source: str = "cloudformation",
    provider: str = "aws",
) -> EmitResult:
    """Build, check and write the Snapshot under ``out_dir``; refuse to overwrite."""
    plan = build_plan(graph, rows, boundary, region, stamp, topology, source, provider)
    return write_plan(plan, out_dir, boundary, region, stamp, provider)


def check_plan(plan: Plan) -> None:
    """Refuse a plan that holds a secret-shaped value (nothing is written yet)."""
    _refuse_secrets(plan)


def write_plan(
    plan: Plan, out_dir: Path, boundary: str, region: str, stamp: str, provider: str = "aws"
) -> EmitResult:
    """Check and write a built plan under ``out_dir``; refuse to overwrite."""
    _refuse_secrets(plan)
    snapshot = out_dir / f"inventory-{provider}-{boundary}-{region}-{stamp}"
    rel_path = out_dir / "relationships.json"
    topo_path = out_dir / "topology.json" if plan.topology is not None else None
    if snapshot.exists() or rel_path.exists() or (topo_path is not None and topo_path.exists()):
        raise IngestError(
            f"{snapshot}, {rel_path} or topology.json already exists; refusing to overwrite"
        )
    for name in sorted(plan.files):
        target = snapshot / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(plan.files[name], encoding="utf-8", newline="\n")
    rel_path.write_text(plan.relationships, encoding="utf-8", newline="\n")
    if topo_path is not None and plan.topology is not None:
        topo_path.write_text(plan.topology, encoding="utf-8", newline="\n")
    return EmitResult(snapshot, rel_path, plan, topo_path)
