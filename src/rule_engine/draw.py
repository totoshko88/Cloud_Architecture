"""Snapshot → ``DiagramSpec`` autogenerator core (Part J; design J2–J5).

This module is the **translator** half of the ``rule-engine-draw`` autogenerator
(release 1.10.0, ``.kiro/specs/provider-diagram-conventions``, Requirement 10,
closing ``docs/REVIEW.md`` gap **G8**). It turns a committed inventory Snapshot
into the *existing* coordinate-free :class:`~rule_engine.layout.model.DiagramSpec`
so the unchanged ``layout()`` + ``build_diagram()`` pipeline can place, route, and
serialize it. It adds **no** geometry type, **no** solver, and **no** lint rule —
it reuses machinery that already exists:

* **role resolution** — :func:`rule_engine.reconcile.role_of`, reused *verbatim*
  (never reimplemented). Every enumerated resource in the Snapshot's per-domain
  JSON is mapped to one of the 16 diagram roles; a resource with no resolvable
  role is **skipped**, never drawn with a look-alike icon (Requirement 10.2).
* **the declaration model** — the existing ``NodeSpec`` / ``EdgeSpec`` /
  ``ContainerSpec`` / ``DiagramSpec`` (design "no new geometry type for J").

The only genuinely new logic here is:

1. :func:`lane_of` — a pure, deterministic role → lane table, consistent with
   the fixed lane order in ``diagram-standards.md`` (Requirement 10.3), and
2. :func:`spec_from_snapshot` — the Snapshot → spec assembly (Requirement 10.4,
   10.5, 10.6, 10.7).

Everything is **pure and offline** (Decision D5): it reads only committed
Snapshot files, never provider state, never a socket, never the wall clock or a
random source. Two runs on the same Snapshot and inputs therefore produce an
identical :class:`DiagramSpec` (Requirement 10.6): resources are placed by a
**stable sort** of their identity, so slot assignment, node order, and container
order do not depend on dict iteration order.

The command front-end (the ``rule-engine-draw`` console script that hands the
spec to ``layout()`` + ``build_diagram()`` and writes the companion / triple) is
task 8, in :mod:`rule_engine.draw_cli`; this module is only the translator.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from rule_engine.constants import PROVIDERS
from rule_engine.reconcile import (
    SnapshotReadError,
    iter_domain_resources,
    role_of,
)

try:  # package-relative when used as ``rule_engine.layout``
    from rule_engine.layout.model import (
        ContainerSpec,
        DiagramSpec,
        EdgeSpec,
        NodeSpec,
    )
except ImportError:  # pragma: no cover - fallback for flat-module execution
    from layout.model import (  # type: ignore[no-redef]
        ContainerSpec,
        DiagramSpec,
        EdgeSpec,
        NodeSpec,
    )

# The landscape node-count ERROR bound (> 50) is owned by the Linter; import it
# so the "split the Snapshot" threshold cannot drift from the rule that would
# otherwise block the produced diagram (Requirement 10.7).
try:
    from rule_engine.linter import LANDSCAPE_NODE_ERROR
except ImportError:  # pragma: no cover - defensive; keep the module importable
    LANDSCAPE_NODE_ERROR = 50


__all__ = [
    "lane_of",
    "spec_from_snapshot",
    "DrawError",
    "SnapshotSplitRequired",
    "LANE_OF",
    "DIAGRAM_TYPES",
]


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #


class DrawError(ValueError):
    """Raised when a Snapshot cannot be turned into a spec (a generation error).

    An unknown provider, an unknown diagram type, or a missing / unreadable
    Snapshot folder is a generation *error* — reported, never a silently empty
    diagram. A resource with no resolvable role is **not** an error (it is
    skipped per :func:`rule_engine.reconcile.role_of`).
    """


class SnapshotSplitRequired(DrawError):
    """Raised when a ``landscape`` exceeds the node-count ERROR bound (> 50).

    Per Requirement 10.7 an over-budget ``landscape`` is reported as "split the
    Snapshot" with **no spec emitted**, rather than emitting a diagram the
    ``node-count`` rule would block. The message names the role-bearing count and
    the bound so an operator knows how far over budget the Snapshot is.
    """


# --------------------------------------------------------------------------- #
# J3 — role → lane (pure, deterministic)
# --------------------------------------------------------------------------- #

# The role → lane table (design J3), consistent with the fixed lane order in
# diagram-standards.md:
#
#   actors → edge → router → async → workers → platform → data → on-premises
#
# (The canonical lane ids in rule_engine.layout.base.LANES spell the two
# multi-word lanes ``async`` and ``platform``; diagram-standards spells them
# "async messaging" and "platform core". The ids below are the LANES spellings,
# which _validate_spec accepts.)
#
# Every one of the 16 diagram roles (nine neutral types + seven presentation
# roles) and the five extended draw roles has a lane. The mapping is total so no
# role-bearing resource is ever dropped for want of a lane.
LANE_OF: dict[str, str] = {
    # Structural boundaries are drawn as containers, not lane-placed service
    # nodes; when a boundary resource is nonetheless surfaced as a node it sits
    # in the edge lane (the outermost tier), never inside a tier it would
    # visually contradict.
    "boundary": "edge",
    "network_boundary": "edge",
    # edge lane — the internet-facing presentation roles.
    "cdn": "edge",
    "dns": "edge",
    "waf": "edge",
    # router lane — load balancing.
    "lb": "router",
    # async lane — messaging.
    "message_queue": "async",
    # workers lane — the compute tiers.
    "serverless_fn": "workers",
    "managed_k8s": "workers",
    "compute_instance": "workers",
    # platform core lane — the model/inference platform.
    "llm_platform": "platform",
    # data lane — every store.
    "object_store": "data",
    "managed_sql": "data",
    "file_system": "data",
    "cache": "data",
    "secrets_store": "data",
    # 1.19.0 extended draw roles (constants.EXTENDED_RESOURCE_TYPES).
    "api_gateway": "router",  # the front door: after the edge, before the compute it routes to
    "sns": "async",
    "ecs": "workers",
    "step_functions": "workers",
    "dynamodb": "data",
    # 1.21.0 AWS widening (constants.EXTENDED_RESOURCE_TYPES).
    "bedrock_agentcore": "platform",  # agent runtime / gateway / memory: the model platform tier
    "kms": "data",  # key store, beside secrets_store
    "ecr": "platform",  # image registry feeding the compute tiers
    "cloudwatch": "platform",  # observability / governance services share the platform tier
    "cloudtrail": "platform",
    "vpc_endpoint": "router",  # private path from the VPC to a regional service
    "iam": "platform",  # identity is cross-cutting; not a data-flow tier
    "opensearch": "data",
    "bedrock_guardrails": "platform",  # model guardrails sit with the model platform
    "bedrock_kb": "data",  # a knowledge base is a retrieval store
    "security_hub": "platform",
    "resilience_hub": "platform",
    "devops_agent": "platform",
    "appconfig": "platform",  # configuration service, like ssm
    "ops_agent": "platform",  # canonical name; devops_agent is the alias
    "server": "platform",  # neutral server glyph (FB-74)
    "workstation": "actors",  # a person's machine, outside the cloud (FB-81)
    "application": "workers",  # neutral application glyph (FB-86)
    "state_file": "data",  # tfstate, lock and similar files (FB-76)
    "container_runtime": "workers",  # a container or its runtime is a worker stage (FB-79)
    "command": "workers",  # a CLI command or script step (FB-76)
    "mediaconvert": "workers",  # transcoding is a worker stage
    "polly": "workers",  # text to speech is a worker stage
    "trusted_advisor": "platform",
    # 1.23.0 PR4 (roles batch 1).
    "athena": "data",
    "cognito": "edge",
    "eventbridge": "async",
    "glue": "workers",
    "kinesis": "async",
    "sagemaker": "platform",
    "guardduty": "platform",
    "config": "platform",
    "ssm": "platform",
    # 1.24.0 (roles batch 2).
    "acm": "platform",
    "network_firewall": "router",  # VPC-edge inspection, beside vpc_endpoint
    "neptune": "data",
    "batch": "workers",
    "aurora": "data",
    "fargate": "workers",
    # 1.25.0: VPC-edge link; its other end is the external on-premises lane.
    "direct_connect": "router",
    # 1.25.0: management-account service, outside the workload account (external lane).
    "organizations": "actors",
}


def lane_of(role: str) -> str:
    """Return the canonical lane for a diagram ``role`` (design J3).

    Pure and deterministic: a fixed table lookup, consistent with the fixed lane
    order in ``diagram-standards.md``. ``role`` is one of the 16 diagram roles
    (:data:`rule_engine.constants.RESOURCE_TYPES`). Raises :class:`DrawError` for
    an unknown role rather than guessing a lane — an unmapped role is a
    programming error (``role_of`` only ever returns one of the 16), never a
    silent mis-placement.
    """
    try:
        return LANE_OF[role]
    except KeyError as exc:
        raise DrawError(f"no lane for role {role!r}") from exc


# --------------------------------------------------------------------------- #
# J4 / J5 — Snapshot → DiagramSpec assembly
# --------------------------------------------------------------------------- #

#: The three user-facing diagram types (diagram-standards → "Choosing the
#: diagram type after inventory"). ``simple`` / ``summary`` are the ``flow`` lint
#: class; ``landscape`` is the ``landscape`` class. ``context`` is the C4
#: Context level (feedback Theme 2): the widest single view — external actors
#: around ONE system block — also the ``flow`` class.
DIAGRAM_TYPES: tuple[str, ...] = (
    "context",
    "simple",
    "summary",
    "landscape",
    "c4-context",
    "c4-container",
    "access",
    "dataflow",
)

#: The ``flow`` node budget (diagram-standards → Node Limit). A ``simple`` /
#: ``summary`` diagram shows the in-scope subset up to this many nodes.
_FLOW_NODE_BUDGET = 12

#: Theme 2: in a C4 Context view every in-cloud resource collapses into a single
#: system block, drawn in the platform-core lane; only EXTERNAL actors / consumers
#: (the external lanes) stay as their own nodes around it. The system block uses
#: the neutral ``external_system`` presentation role so no provider icon stands
#: in for "the whole system", and reads as a black box per C4 Context.
_CONTEXT_SYSTEM_ROLE = "external_system"


def _manifest_field(manifest_text: str, field: str) -> str | None:
    """Extract one ``| field | value |`` cell from a Snapshot manifest table.

    The Collector writes the seven mandatory fields as a Markdown table in
    ``00-MANIFEST.md`` (inventory-standards §4), e.g. ``| boundary_id | 123 |``.
    Returns the trimmed value for ``field`` (case-insensitive on the key), or
    ``None`` when the field is absent. Pure text parsing — reads no provider
    state.
    """
    pattern = re.compile(
        r"^\s*\|\s*" + re.escape(field) + r"\s*\|\s*(.+?)\s*\|\s*$",
        re.IGNORECASE | re.MULTILINE,
    )
    m = pattern.search(manifest_text)
    if not m:
        return None
    value = m.group(1).strip()
    return value or None


def _read_manifest(snapshot_dir: Path) -> tuple[str, str]:
    """Return ``(boundary_id, region)`` read from the Snapshot's manifest.

    Reads ``00-MANIFEST.md`` at the Snapshot root (inventory-standards §4) and
    extracts ``boundary_id`` and the first region of ``region_set``. Falls back
    to parsing the ``inventory-<provider>-<boundary>-<region>-<ts>`` folder name
    when a field is absent, so a Snapshot with a terse manifest still yields the
    container labels. Both are *labels* only — coordinate-free container
    metadata, never geometry.
    """
    boundary_id: str | None = None
    region: str | None = None
    manifest = snapshot_dir / "00-MANIFEST.md"
    if manifest.is_file():
        try:
            text = manifest.read_text(encoding="utf-8")
        except OSError:
            text = ""
        if text:
            boundary_id = _manifest_field(text, "boundary_id")
            region_set = _manifest_field(text, "region_set")
            if region_set:
                # region_set may list several regions; take the first, stably.
                region = re.split(r"[,\s]+", region_set.strip())[0] or None

    # Fall back to the folder name convention when a field is missing.
    if boundary_id is None or region is None:
        fb_boundary, fb_region = _boundary_region_from_name(snapshot_dir.name)
        boundary_id = boundary_id or fb_boundary
        region = region or fb_region

    return boundary_id or "boundary", region or "region"


def _boundary_region_from_name(folder: str) -> tuple[str | None, str | None]:
    """Parse ``inventory-<provider>-<boundary>-<region>-<YYYY-MM-DD_HHMM>``.

    The boundary and region can themselves contain hyphens, so the trailing
    ``<YYYY-MM-DD_HHMM>`` timestamp is stripped first, then the leading
    ``inventory-<provider>-`` prefix; what remains is ``<boundary>-<region>``. The
    region is taken as the final ``-``-segment and the boundary as the rest — a
    best-effort recovery used only when the manifest omits a field.
    """
    name = folder
    # Strip the trailing UTC timestamp: -YYYY-MM-DD_HHMM
    name = re.sub(r"-\d{4}-\d{2}-\d{2}_\d{4}$", "", name)
    parts = name.split("-")
    if len(parts) < 4 or parts[0] != "inventory":
        return None, None
    # parts[1] is the provider; the remainder is <boundary>...-<region>.
    remainder = parts[2:]
    if len(remainder) < 2:
        return None, None
    region = remainder[-1]
    boundary = "-".join(remainder[:-1])
    return boundary or None, region or None


def _resource_identity(resource: Mapping[str, Any]) -> str:
    """Return a stable identity string for a Snapshot resource.

    Prefers ``id`` then ``arn`` then ``name`` (the durable identifiers), falling
    back to a sorted-key repr so *every* resource has a deterministic identity to
    stable-sort by. Only identity/name metadata is read — never a secret value.
    Reused as the ``NodeSpec.id`` seed and as the stable-sort key.
    """
    for key in ("id", "arn", "name"):
        value = resource.get(key)
        if value is not None and str(value) != "":
            return str(value)
    # Deterministic fallback: sorted (key, value) pairs.
    return repr(sorted((str(k), str(v)) for k, v in resource.items()))


def _slug(text: str) -> str:
    """Filesystem/id-safe slug (lowercase, ``[a-z0-9_-]`` only).

    Matches the node-id character set the diagram standards allow unquoted and
    keeps ids stable across runs. An empty result collapses to ``node``.
    """
    slug = re.sub(r"[^A-Za-z0-9]+", "-", str(text)).strip("-").lower()
    return slug or "node"


def _iter_snapshot_resources(
    snapshot_dir: Path, provider: str
) -> list[tuple[Mapping[str, Any], str]]:
    """Return every ``(resource, role)`` in the Snapshot, role-resolvable only.

    Walks the committed per-domain JSON files at the Snapshot root in **sorted
    filename order** (deterministic), maps each resource through the reused
    :func:`rule_engine.reconcile.role_of`, and keeps only those that resolve to a
    role — a resource with no role is skipped, never drawn (Requirement 10.2).
    ``failures.json`` is a collector artefact, not a domain file, and is skipped.

    Offline (Decision D5): reads only committed ``*.json`` files. Propagates
    :class:`rule_engine.reconcile.SnapshotReadError` as a :class:`DrawError` for
    a domain file that does not parse.
    """
    out: list[tuple[Mapping[str, Any], str]] = []
    for domain_file in sorted(snapshot_dir.glob("*.json")):
        if domain_file.name == "failures.json":
            continue
        try:
            resources = list(iter_domain_resources(domain_file))
        except SnapshotReadError as exc:
            raise DrawError(str(exc)) from exc
        for resource in resources:
            role = role_of(resource, provider)
            if role is not None:
                out.append((resource, role))
    return out


def spec_from_snapshot(
    snapshot_dir: Any,
    provider: str,
    diagram_type: str,
    relationships: Sequence[Mapping[str, Any]] | None = None,
    topology: Mapping[str, Any] | None = None,
) -> DiagramSpec:
    """Build a coordinate-free :class:`DiagramSpec` from a committed Snapshot.

    1.11.0 WS4: ``c4-context`` is an alias of ``context`` (one system black-box
    + external actors), and ``c4-container`` reuses the ``summary`` geometry;
    the C4 LOOK is applied separately by ``--style c4`` at render time, so the
    GEOMETRY of a C4 diagram is the same flow geometry — C4 is a style mode, not
    a new geometry class.

    This is the design's J4/J5 assembly, reusing J2 (``reconcile.role_of``) and
    J3 (:func:`lane_of`):

    * **Resolve** every enumerated resource to a role via the reused
      :func:`rule_engine.reconcile.role_of`; skip a resource with no resolvable
      role — never draw a look-alike (Requirement 10.2).
    * **Lane** each role via :func:`lane_of` (Requirement 10.3).
    * **Containers** — derive an account ``ContainerSpec`` (and its label) from
      the manifest ``boundary_id`` / ``region_set`` (Requirement 10.3). A single
      account boundary is emitted; region/AZ nesting is left to a supplied
      topology (this core places every node in the account band, region ``""``).
    * **Nodes** — one :class:`NodeSpec` per role-bearing resource, its ``slot``
      assigned by a **stable sort** of ``(lane_index, resource_identity)`` within
      each lane so two runs produce identical specs (Requirement 10.6).
    * **Edges** — one :class:`EdgeSpec` per supplied Relationship_Input; **no**
      edge is invented when ``relationships`` is absent (Requirement 10.5).

    Coverage by type (Requirement 10.4, 10.7):

    * ``landscape`` — every role-bearing resource is a node (total coverage), so
      the produced diagram passes ``rule-engine-reconcile``. A ``landscape`` whose
      role-bearing count exceeds the ``node-count`` ERROR bound (> 50) raises
      :class:`SnapshotSplitRequired` with **no spec emitted**.
    * ``simple`` / ``summary`` — the in-scope subset, capped at the ``flow`` node
      budget (12); the first 12 role-bearing resources by the same stable order.
      A ``summary`` over that budget is instead grouped, one node per group
      (:func:`_group_resources`), so every resource is represented (1.21.0).

    ``topology`` (1.19.0, optional, ``simple`` / ``summary`` / ``landscape`` /
    ``dataflow`` only) is the ``{containers, members}`` mapping that
    ``rule-engine-ingest --topology`` writes: it nests the nodes in region, VPC
    and subnet containers (see :func:`_apply_topology`). ``None`` (default) keeps
    the single account box, byte-identical to before.

    Deterministic and offline: no wall-clock, no randomness, no dict-order
    dependence (Requirement 10.6, Decision D5).
    """
    provider = str(provider)
    if provider not in PROVIDERS:
        raise DrawError(f"unknown provider {provider!r} (expected one of {PROVIDERS})")
    diagram_type = str(diagram_type).lower()
    if diagram_type not in DIAGRAM_TYPES:
        raise DrawError(f"unknown diagram type {diagram_type!r} (expected one of {DIAGRAM_TYPES})")
    # 1.11.0 WS4: C4 type names reuse an existing flow geometry; the C4 LOOK is
    # applied by --style c4 at render time, not by a different spec shape.
    diagram_type = {"c4-context": "context", "c4-container": "c4-container"}.get(
        diagram_type, diagram_type
    )

    snap = Path(snapshot_dir)
    if not snap.is_dir():
        raise DrawError(f"snapshot folder not found: {snap}")

    boundary_id, region = _read_manifest(snap)

    resolved = _iter_snapshot_resources(snap, provider)
    if topology is not None and diagram_type in ("context", "c4-container", "access"):
        raise DrawError(f"--topology is not supported for diagram type {diagram_type!r}")

    # Coverage-by-type + over-budget guard (Requirement 10.4, 10.7).
    # 1.11.0 WS8: a dataflow diagram is a landscape-class as-built (completeness
    # on one canvas, like a network as-built), so it reuses the landscape
    # geometry path — it is the companion diagram_type + the data-classification
    # lint that make it a dataflow, not a different spec shape.
    is_landscape = diagram_type in ("landscape", "dataflow")
    if is_landscape:
        if len(resolved) > LANDSCAPE_NODE_ERROR:
            raise SnapshotSplitRequired(
                f"landscape has {len(resolved)} role-bearing resources, over the "
                f"node-count ERROR bound of {LANDSCAPE_NODE_ERROR}; split the "
                "Snapshot into smaller boundaries and draw each separately"
            )

    # Theme 2: C4 Context view — external actors/consumers around ONE system
    # block (the whole cloud as a black box). Built separately: it does not use
    # the per-lane subset-and-slot assembly below.
    if diagram_type == "context":
        return _context_spec(provider, boundary_id, region, resolved, relationships)

    # 1.11.0 WS4: C4 Container view — one level inside the system box. In-cloud
    # resources become NEUTRAL container boxes (no provider icon) grouped in a
    # single system boundary, external actors around them. Built separately for
    # the same reason as Context.
    if diagram_type == "c4-container":
        return _c4_container_spec(provider, boundary_id, region, resolved, relationships)

    # 1.11.0 WS7: access diagram type — aggregate the account into a small
    # principal → policy → resource graph read left-to-right. Built separately
    # (its own role/lane mapping), reached only for diagram_type == "access".
    if diagram_type == "access":
        return _access_spec(provider, boundary_id, region, resolved, relationships)

    # Stable ordering: sort every resolved resource by (lane index, identity) so
    # slot assignment is deterministic and independent of file/dict order.
    lane_names = _lane_order()
    lane_rank = {name: i for i, name in enumerate(lane_names)}

    ordered = sorted(
        resolved,
        key=lambda pair: (
            lane_rank.get(lane_of(pair[1]), len(lane_names)),
            _resource_identity(pair[0]),
        ),
    )

    grouped_summary = diagram_type == "summary" and len(ordered) > _FLOW_NODE_BUDGET
    if not is_landscape and not grouped_summary:
        # simple (and a summary that already fits): the in-scope subset, capped
        # at the flow node budget.
        ordered = ordered[:_FLOW_NODE_BUDGET]

    if grouped_summary:
        return _grouped_summary_spec(
            provider, boundary_id, region, diagram_type, ordered, relationships, topology
        )

    # Build nodes with a per-lane slot counter (assigned in stable order) and a
    # unique, deterministic id per node.
    nodes: list[NodeSpec] = []
    slot_by_lane: dict[str, int] = {}
    used_ids: dict[str, int] = {}
    id_by_resource_identity: dict[str, str] = {}
    for resource, role in ordered:
        lane = lane_of(role)
        slot = slot_by_lane.get(lane, 0)
        slot_by_lane[lane] = slot + 1

        identity = _resource_identity(resource)
        base_id = _slug(identity)
        node_id = base_id
        # Disambiguate the rare id collision deterministically.
        if node_id in used_ids:
            used_ids[base_id] += 1
            node_id = f"{base_id}-{used_ids[base_id]}"
        else:
            used_ids[base_id] = 0
        id_by_resource_identity.setdefault(identity, node_id)

        nodes.append(
            NodeSpec(
                id=node_id,
                role=role,
                lane=lane,
                region="",
                slot=slot,
            )
        )

    # Containers: one account boundary derived from the manifest boundary meta.
    containers: tuple[ContainerSpec, ...] = (
        ContainerSpec(
            id="boundary-account",
            kind="account",
            region="",
            parent=None,
            label_key="account",
        ),
    )

    # Edges: one per supplied relationship; none invented when absent
    # (Requirement 10.5). A relationship names source/target by node id (the slug
    # of a resource identity) or by a raw resource identity we can map.
    edges = _edges_from_relationships(relationships, {n.id for n in nodes})

    captions: tuple[tuple[str, str], ...] = ()
    if topology is not None:
        nodes, containers, captions = _apply_topology(nodes, containers, topology, region)

    axis = "north-south" if is_landscape else "left-right"
    diagram_id = f"{provider}-{_slug(boundary_id)}-{diagram_type}"
    diagram_name = diagram_id
    title = f"{provider} {diagram_type} — {boundary_id} / {region}"

    return DiagramSpec(
        diagram_id=diagram_id,
        diagram_name=diagram_name,
        axis=axis,
        nodes=tuple(nodes),
        edges=edges,
        containers=containers,
        flow_lines=(),
        title=title,
        container_captions=captions,
    )


#: Longest member line of a grouped-summary label (chars), the same caption
#: width a drawn slug label keeps (``draw_cli._SLUG_LINE_CHARS``).
_GROUP_MEMBER_CHARS = 18


def _group_label(family: str, count: int, members: Sequence[str]) -> str:
    """``<family> (<n>)<br><member>, <member>`` for a grouped-summary node.

    Stays inside the ``node-label-length`` cap (4 words, 40 chars): the family is
    one hyphenated token, so the head is two words and at most two members
    follow, joined while the line fits ``_GROUP_MEMBER_CHARS``. The first member
    is cut to that width when it alone is longer. ``members`` arrive already in
    the stable (lane, identity) order, so the label is deterministic."""
    line = ""
    for member in members[:2]:
        text = f"{line}, {member}" if line else member
        if len(text) > _GROUP_MEMBER_CHARS:
            if not line:
                line = member[:_GROUP_MEMBER_CHARS].rstrip("-")
            break
        line = text
    return f"{family} ({count})<br>{line}"


def _group_resources(
    ordered: Sequence[tuple[Mapping[str, Any], str]],
) -> list[tuple[str, str, str, list[tuple[Mapping[str, Any], str]]]]:
    """Group role-bearing resources into at most ``_FLOW_NODE_BUDGET`` groups.

    Returns ``(group id, lane, family, members)`` tuples, ``members`` being the
    ``(resource, role)`` pairs in the input (stable) order. The finest key that
    fits the budget wins: ``(lane, role)``, else ``(lane, scope)``, else the lane
    alone (at most eight groups). Every resource lands in exactly one group, so
    nothing is dropped. Group ids are ``grp-<key>``, unique by construction."""
    from rule_engine.layout.base import ROLE_SCOPE

    def key_role(pair: tuple[Mapping[str, Any], str]) -> tuple[str, ...]:
        return (lane_of(pair[1]), pair[1])

    def key_scope(pair: tuple[Mapping[str, Any], str]) -> tuple[str, ...]:
        return (lane_of(pair[1]), ROLE_SCOPE.get(pair[1], "regional"))

    def key_lane(pair: tuple[Mapping[str, Any], str]) -> tuple[str, ...]:
        return (lane_of(pair[1]),)

    for keyer in (key_role, key_scope, key_lane):
        grouped: dict[tuple[str, ...], list[tuple[Mapping[str, Any], str]]] = {}
        for pair in ordered:
            grouped.setdefault(keyer(pair), []).append(pair)
        if len(grouped) <= _FLOW_NODE_BUDGET:
            break
    out = []
    for key, members in grouped.items():  # insertion order == stable (lane, identity) order
        family = key[1] if keyer is key_role else "-".join(key)
        out.append(
            (f"grp-{'-'.join(_slug(k) for k in key)}", key[0], family.replace("_", "-"), members)
        )
    return out


def _grouped_summary_spec(
    provider: str,
    boundary_id: str,
    region: str,
    diagram_type: str,
    ordered: Sequence[tuple[Mapping[str, Any], str]],
    relationships: Sequence[Mapping[str, Any]] | None,
    topology: Mapping[str, Any] | None,
) -> DiagramSpec:
    """A ``summary`` of a Snapshot with more resources than the flow budget.

    One node per group (:func:`_group_resources`), labelled with its count and
    its first members, so every resource is represented (1.21.0; before, only
    the first 12 were drawn). A relationship is re-pointed at its endpoints'
    groups; one inside a group is dropped and parallel ones collapse to the
    first, so no edge is invented. A topology member list is re-pointed the same
    way when all of a group's resources share one container (shortcut: a group
    that spans containers falls to the region box; upgrade by splitting groups
    by container)."""
    groups = _group_resources(ordered)
    slot_by_lane: dict[str, int] = {}
    nodes: list[NodeSpec] = []
    labels: list[tuple[str, str]] = []
    group_of: dict[str, str] = {}
    for gid, lane, family, members in groups:
        slot = slot_by_lane.get(lane, 0)
        slot_by_lane[lane] = slot + 1
        roles = sorted({r for _, r in members})
        role = max(roles, key=lambda r: (sum(1 for _, m in members if m == r), r))
        nodes.append(NodeSpec(id=gid, role=role, lane=lane, region="", slot=slot))
        idents = [_resource_identity(res) for res, _ in members]
        labels.append((gid, _group_label(family, len(members), [_slug(i) for i in idents])))
        for ident in idents:
            group_of.setdefault(ident, gid)
            group_of.setdefault(_slug(ident), gid)

    rels: list[Mapping[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for rel in relationships or ():
        if not isinstance(rel, Mapping):
            continue
        src = group_of.get(str(rel.get("source")))
        dst = group_of.get(str(rel.get("target")))
        if src is None or dst is None or src == dst or (src, dst) in seen:
            continue
        seen.add((src, dst))
        rels.append({**rel, "source": src, "target": dst})
    edges = _edges_from_relationships(rels, {n.id for n in nodes})

    containers: tuple[ContainerSpec, ...] = (
        ContainerSpec(
            id="boundary-account", kind="account", region="", parent=None, label_key="account"
        ),
    )
    captions: tuple[tuple[str, str], ...] = ()
    if topology is not None:
        homes: dict[str, set[str]] = {}
        listed: dict[str, int] = {}
        raw = topology.get("members", [])
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, Mapping):
                continue
            home = group_of.get(str(item.get("node", "")))
            if home is not None:
                homes.setdefault(home, set()).add(str(item.get("container", "")))
                listed[home] = listed.get(home, 0) + 1
        sizes = {gid: len(members) for gid, _lane, _family, members in groups}
        regrouped = {
            **topology,
            "members": [
                {"node": gid, "container": next(iter(cs))}
                for gid, cs in sorted(homes.items())
                if len(cs) == 1 and listed.get(gid) == sizes[gid]
            ],
        }
        nodes, containers, captions = _apply_topology(nodes, containers, regrouped, region)

    diagram_id = f"{provider}-{_slug(boundary_id)}-{diagram_type}"
    return DiagramSpec(
        diagram_id=diagram_id,
        diagram_name=diagram_id,
        axis="left-right",
        nodes=tuple(nodes),
        edges=edges,
        containers=containers,
        flow_lines=(),
        title=f"{provider} {diagram_type} — {boundary_id} / {region}",
        container_captions=captions,
        node_labels=tuple(labels),
        group_members=tuple(
            (gid, tuple(_resource_identity(res) for res, _ in members))
            for gid, _lane, _family, members in groups
        ),
    )


_TOPOLOGY_KINDS = ("vpc", "subnet")
_TOPOLOGY_REGION_ID = "topo-region"


def _topology_containers(topology: Mapping[str, Any]) -> list[tuple[str, str, str | None, str]]:
    """Validate ``topology['containers']``: ``[(id, kind, parent, label)]`` in input order."""
    raw = topology.get("containers") if isinstance(topology, Mapping) else None
    if not isinstance(raw, list):
        raise DrawError("topology needs a 'containers' list")
    out: list[tuple[str, str, str | None, str]] = []
    kinds: dict[str, str] = {}
    for item in raw:
        if not isinstance(item, Mapping):
            raise DrawError("topology container entries must be mappings")
        cid, kind = str(item.get("id", "")), str(item.get("kind", ""))
        parent = item.get("parent")
        if not cid or cid in kinds:
            raise DrawError(f"topology container id {cid!r} is empty or repeated")
        if kind not in _TOPOLOGY_KINDS:
            raise DrawError(f"topology container {cid!r}: kind must be one of {_TOPOLOGY_KINDS}")
        if (kind == "vpc") != (parent is None):
            raise DrawError(f"topology container {cid!r}: a vpc has no parent, a subnet has one")
        kinds[cid] = kind
        out.append(
            (cid, kind, None if parent is None else str(parent), str(item.get("label", cid)))
        )
    for cid, _kind, parent, _ in out:
        if parent is not None and kinds.get(parent) != "vpc":
            raise DrawError(f"topology subnet {cid!r}: parent {parent!r} is not a declared vpc")
    return out


def _topology_members(topology: Mapping[str, Any], known: Mapping[str, str]) -> dict[str, str]:
    """``{node id: topology container id}`` from ``topology['members']`` (unknown nodes skipped)."""
    raw = topology.get("members", [])
    if not isinstance(raw, list):
        raise DrawError("topology 'members' must be a list")
    members: dict[str, str] = {}
    for item in raw:
        if not isinstance(item, Mapping):
            raise DrawError("topology member entries must be mappings")
        node, cid = _slug(str(item.get("node", ""))), str(item.get("container", ""))
        if cid not in known:
            raise DrawError(f"topology member {node!r}: unknown container {cid!r}")
        members.setdefault(node, cid)
    return members


def _apply_topology(
    nodes: Sequence[NodeSpec],
    account: tuple[ContainerSpec, ...],
    topology: Mapping[str, Any],
    region_label: str,
) -> tuple[list[NodeSpec], tuple[ContainerSpec, ...], tuple[tuple[str, str], ...]]:
    """Nest ``nodes`` in account ⊃ region ⊃ VPC ⊃ subnet containers (1.19.0).

    Placement follows the service scope table (provider-profiles): a
    network-scoped role goes to its subnet (else its VPC), a regional role to the
    region box outside every VPC, a global role (CDN, DNS, WAF) sits above the
    region. A network role with no placement (or placed in a VPC that has subnets: the layout
    engine overlaps VPC-direct nodes with subnet nodes) goes to the region box,
    where the ``scope-placement`` layout warning reports it. A global role is an ``account-north`` band above the region.
    Without a VPC the input is returned unchanged (flat account box).
    """
    from rule_engine.layout.base import ROLE_SCOPE

    declared = _topology_containers(topology)
    if not any(kind == "vpc" for _, kind, _, _ in declared):
        return list(nodes), account, ()
    cid_of = {cid: f"topo-{_slug(cid)}" for cid, _, _, _ in declared}
    if len(set(cid_of.values())) != len(cid_of) or {n.id for n in nodes} & {
        *cid_of.values(),
        _TOPOLOGY_REGION_ID,
    }:
        raise DrawError("topology container ids collide with each other or with a node id")
    kind_of = {cid: kind for cid, kind, _, _ in declared}
    members = _topology_members(topology, kind_of)
    subnetted = {parent for _, kind, parent, _ in declared if kind == "subnet"}
    slot_by: dict[str, int] = {}
    placed: list[NodeSpec] = []
    for n in nodes:  # input order is the stable (lane, identity) order
        scope = ROLE_SCOPE.get(n.role, "regional")
        home = members.get(n.id)
        band = "account-north" if scope == "global" else None
        if home in subnetted:  # shortcut: the engine cannot place a VPC-direct node beside subnets
            home = None
        container = cid_of[home] if scope == "network" and home is not None else _TOPOLOGY_REGION_ID
        if container == _TOPOLOGY_REGION_ID and band is None:
            band = "south"  # region-direct nodes: one row under the VPC, not the columnar logic
        slot = slot_by.get(n.lane, 0)
        slot_by[n.lane] = slot + 1
        placed.append(dataclasses.replace(n, region="a", slot=slot, container=container, band=band))
    # Keep only containers that hold something (the engine rejects an empty one).
    used = {n.container for n in placed}
    kept_subnets = [d for d in declared if d[1] == "subnet" and cid_of[d[0]] in used]
    parents = {d[2] for d in kept_subnets}
    kept = [d for d in declared if d in kept_subnets]
    kept += [d for d in declared if d[1] == "vpc" and (cid_of[d[0]] in used or d[0] in parents)]
    if not any(kind == "vpc" for _, kind, _, _ in kept):
        return list(nodes), account, ()  # nothing sits in a VPC: the flat account box
    kept.sort(key=lambda d: (d[1] != "vpc", d[0]))  # VPCs first, then subnets, by id
    containers = [
        *account,
        ContainerSpec(_TOPOLOGY_REGION_ID, "region", "a", account[0].id, "region"),
        *(
            ContainerSpec(
                cid_of[cid],
                kind,
                "a",
                _TOPOLOGY_REGION_ID if parent is None else cid_of[parent],
                kind,
            )
            for cid, kind, parent, _ in kept
        ),
    ]
    captions = [(_TOPOLOGY_REGION_ID, region_label)] + [
        (cid_of[cid], f"{kind} {label}") for cid, kind, _, label in kept
    ]
    return placed, tuple(containers), tuple(captions)


def _context_spec(
    provider: str,
    boundary_id: str,
    region: str,
    resolved: Sequence[tuple[Any, str]],
    relationships: Sequence[Mapping[str, Any]] | None,
) -> DiagramSpec:
    """Build a C4 **Context** spec (feedback Theme 2): the widest single view.

    The whole cloud system is drawn as ONE black-box ``system`` node (the neutral
    ``external_system`` role, so no single provider icon stands in for the whole
    system), surrounded by its **external** actors / consumers — the resources
    whose lane is an external lane (``actors`` / ``on-premises``). Every in-cloud
    resource collapses into the system node, and any supplied relationship that
    touched an in-cloud resource is redirected to the system node (self-loops
    and duplicates dropped), so the context diagram answers "who uses the system
    and what does it talk to" at a glance.

    ``flow`` class, left→right axis, no account boundary — the system is a box,
    not a nested account tree (C4 Context does not open the box). The companion
    carries ``diagram_type: context`` (``_CLASS_OF`` → ``flow``).
    """
    try:
        from rule_engine.layout.base import EXTERNAL_LANES
    except ImportError:  # pragma: no cover - flat-module fallback
        from layout.base import EXTERNAL_LANES  # type: ignore[no-redef]

    # Stable order for deterministic slot assignment.
    lane_names = _lane_order()
    lane_rank = {name: i for i, name in enumerate(lane_names)}
    ordered = sorted(
        resolved,
        key=lambda pair: (
            lane_rank.get(lane_of(pair[1]), len(lane_names)),
            _resource_identity(pair[0]),
        ),
    )

    nodes: list[NodeSpec] = []
    slot_by_lane: dict[str, int] = {}
    used_ids: dict[str, int] = {}
    # Map every in-cloud resource identity's slug to the single system node id,
    # so a relationship naming an internal resource reconnects to the system.
    SYSTEM_ID = "system"
    cloud_slugs: set = set()
    for resource, role in ordered:
        lane = lane_of(role)
        identity = _resource_identity(resource)
        base_id = _slug(identity)
        if lane not in EXTERNAL_LANES:
            cloud_slugs.add(base_id)
            continue  # collapses into the system node
        node_id = base_id
        if node_id in used_ids:
            used_ids[base_id] += 1
            node_id = f"{base_id}-{used_ids[base_id]}"
        else:
            used_ids[base_id] = 0
        slot = slot_by_lane.get(lane, 0)
        slot_by_lane[lane] = slot + 1
        nodes.append(NodeSpec(id=node_id, role=role, lane=lane, region="", slot=slot))

    # The one system block, in the platform-core lane between the external lanes.
    nodes.append(
        NodeSpec(id=SYSTEM_ID, role=_CONTEXT_SYSTEM_ROLE, lane="platform", region="", slot=0)
    )

    # Redirect relationships: an endpoint resolving to a collapsed cloud resource
    # becomes the system node; keep only edges between two distinct surviving ids.
    external_ids = {n.id for n in nodes}
    redirected: list[Mapping[str, Any]] = []
    for rel in relationships or ():
        src = str(rel.get("source", ""))
        tgt = str(rel.get("target", ""))
        s = SYSTEM_ID if _slug(src) in cloud_slugs else src
        t = SYSTEM_ID if _slug(tgt) in cloud_slugs else tgt
        if s == t:
            continue  # self-loop after collapse
        redirected.append({**rel, "source": s, "target": t})
    edges = _edges_from_relationships(redirected, external_ids)

    diagram_id = f"{provider}-{_slug(boundary_id)}-context"
    return DiagramSpec(
        diagram_id=diagram_id,
        diagram_name=diagram_id,
        axis="left-right",
        nodes=tuple(nodes),
        edges=edges,
        containers=(),  # C4 Context does not open the system box
        flow_lines=(),
        title=f"{provider} context — {boundary_id} / {region}",
    )


def _c4_container_spec(
    provider: str,
    boundary_id: str,
    region: str,
    resolved: Sequence[tuple[Any, str]],
    relationships: Sequence[Mapping[str, Any]] | None,
) -> DiagramSpec:
    """Build a C4 **Container** spec (1.11.0 WS4): one level inside the system.

    Where C4 Context (``_context_spec``) draws the whole cloud as ONE black box,
    the Container view opens that box exactly one level: every in-cloud resource
    becomes a NEUTRAL container box — the ``external_system`` presentation role,
    so **no provider icon** stands in for it (C4 is implementation-agnostic) —
    nested inside a single system boundary, with the external actors / consumers
    drawn around it (same external-lane rule as Context). The ``style=c4`` box
    renderer then paints each as a labelled box with ``[Container: role]``.

    ``flow`` class, left→right axis. In-cloud boxes are capped at the flow node
    budget (a Container view is a summary, not an inventory); the companion
    carries ``diagram_type: c4-container`` (``_CLASS_OF`` → ``flow``). Byte-inert
    for every non-C4 type — this path is only reached for ``c4-container``.
    """
    try:
        from rule_engine.layout.base import EXTERNAL_LANES
    except ImportError:  # pragma: no cover - flat-module fallback
        from layout.base import EXTERNAL_LANES  # type: ignore[no-redef]

    lane_names = _lane_order()
    lane_rank = {name: i for i, name in enumerate(lane_names)}
    ordered = sorted(
        resolved,
        key=lambda pair: (
            lane_rank.get(lane_of(pair[1]), len(lane_names)),
            _resource_identity(pair[0]),
        ),
    )

    SYSTEM_BOUNDARY = "system-boundary"
    nodes: list[NodeSpec] = []
    slot_by_lane: dict[str, int] = {}
    used_ids: dict[str, int] = {}
    # A resource-identity slug → node id map, so a relationship naming a raw
    # identity still connects after the per-lane slot assignment.
    id_by_slug: dict[str, str] = {}
    # External actors stay outside the system boundary; in-cloud resources become
    # neutral container boxes nested inside it. Both carry the neutral
    # ``external_system`` role so no provider glyph is emitted.
    in_cloud_count = 0
    for resource, role in ordered:
        lane = lane_of(role)
        is_external = lane in EXTERNAL_LANES
        if not is_external:
            if in_cloud_count >= _FLOW_NODE_BUDGET:
                continue  # a Container view is a summary, not an inventory
            in_cloud_count += 1
        base_id = _slug(_resource_identity(resource))
        node_id = base_id
        if node_id in used_ids:
            used_ids[base_id] += 1
            node_id = f"{base_id}-{used_ids[base_id]}"
        else:
            used_ids[base_id] = 0
        id_by_slug.setdefault(base_id, node_id)
        slot = slot_by_lane.get(lane, 0)
        slot_by_lane[lane] = slot + 1
        nodes.append(
            NodeSpec(
                id=node_id,
                # C4 is implementation-agnostic: every box is the neutral
                # presentation role, never the resource's provider role.
                role=_CONTEXT_SYSTEM_ROLE,
                lane=lane,
                region="",
                slot=slot,
                # In-cloud boxes nest in the system boundary; actors do not.
                sub=0,
                container=None if is_external else SYSTEM_BOUNDARY,
            )
        )

    node_ids = {n.id for n in nodes}
    edges = _edges_from_relationships(relationships, node_ids)

    # One system boundary that holds the container boxes. It must be a MEMBERSHIP
    # container (a region kind — ``vpc``), not the ``account`` envelope: the spec
    # validator only lets a node belong to a region container, never the account
    # box. C4 names the system, so the boundary is labelled as the system, not a
    # cloud account.
    containers: tuple[ContainerSpec, ...] = (
        ContainerSpec(
            id=SYSTEM_BOUNDARY,
            kind="vpc",
            region="",
            parent=None,
            label_key="account",
        ),
    )

    diagram_id = f"{provider}-{_slug(boundary_id)}-c4-container"
    return DiagramSpec(
        diagram_id=diagram_id,
        diagram_name=diagram_id,
        axis="left-right",
        nodes=tuple(nodes),
        edges=edges,
        containers=containers,
        flow_lines=(),
        title=f"{provider} container — {boundary_id} / {region}",
    )


def _lane_order() -> tuple[str, ...]:
    """Return the canonical lane order (LANES), for stable per-lane ranking."""
    try:
        from rule_engine.layout.base import LANES
    except ImportError:  # pragma: no cover - flat-module fallback
        from layout.base import LANES  # type: ignore[no-redef]
    return tuple(LANES)


# 1.11.0 WS7 — access diagram role/lane mapping. An access diagram reads
# left→right as principal → policy → resource (Req 7 AC4). The three access
# roles are placed in three lanes whose LANES ordinals ascend left→right, so the
# left-right axis lays them out in that order: a principal in ``actors`` (0), a
# policy in ``router`` (2), a resource in ``data`` (6).
_ACCESS_ROLE_LANE = {"principal": "actors", "policy": "router", "resource": "data"}

#: Map a resolved resource's ORIGINAL lane to its aggregated access role. An
#: external actor / on-premises caller is a ``principal``; a control-plane / edge
#: / routing service is a ``policy`` (the grant point); everything that holds or
#: processes state is a ``resource`` (the object access is granted to). This is
#: the aggregation that collapses a large account into the small graph.
_ACCESS_LANE_TO_ROLE = {
    "actors": "principal",
    "on-premises": "principal",
    "edge": "policy",
    "router": "policy",
    "platform": "policy",
    "async": "resource",
    "workers": "resource",
    "data": "resource",
}


def _access_spec(
    provider: str,
    boundary_id: str,
    region: str,
    resolved: Sequence[tuple[Any, str]],
    relationships: Sequence[Mapping[str, Any]] | None,
) -> DiagramSpec:
    """Build an ``access`` spec (1.11.0 WS7, Req 7 AC4): a small IAM-style graph.

    An access diagram answers "who can reach what", so a large account is
    AGGREGATED into three columns read left→right — **principal → policy →
    resource** — rather than drawn as an exploded service mesh. Each resolved
    resource is mapped to one of the three access roles by its original lane
    (:data:`_ACCESS_LANE_TO_ROLE`): an external/on-prem caller is a principal, a
    control-plane/edge/routing service is a policy, a stateful service is a
    resource. Each role lands in a lane whose ordinal ascends left→right
    (:data:`_ACCESS_ROLE_LANE`), so the ``left-right`` axis renders the chain in
    order. Capped at the flow node budget (the ``access`` profile's node_cap) —
    the whole point is a SMALL graph; the ``access-aggregation`` lint rule flags
    a diagram that overflows the cap. ``flow`` class. Reached only for
    ``diagram_type == "access"``, so byte-inert for every other type.
    """
    ordered = sorted(resolved, key=lambda pair: _resource_identity(pair[0]))
    nodes: list[NodeSpec] = []
    slot_by_lane: dict[str, int] = {}
    used_ids: dict[str, int] = {}
    count = 0
    for resource, orig_role in ordered:
        if count >= _FLOW_NODE_BUDGET:
            break  # an access diagram is a small aggregated graph, not inventory
        access_role = _ACCESS_LANE_TO_ROLE.get(lane_of(orig_role), "resource")
        lane = _ACCESS_ROLE_LANE[access_role]
        base_id = _slug(_resource_identity(resource))
        node_id = base_id
        if node_id in used_ids:
            used_ids[base_id] += 1
            node_id = f"{base_id}-{used_ids[base_id]}"
        else:
            used_ids[base_id] = 0
        slot = slot_by_lane.get(lane, 0)
        slot_by_lane[lane] = slot + 1
        nodes.append(NodeSpec(id=node_id, role=access_role, lane=lane, region="", slot=slot))
        count += 1  # noqa: SIM113

    edges = _edges_from_relationships(relationships, {n.id for n in nodes})
    diagram_id = f"{provider}-{_slug(boundary_id)}-access"
    return DiagramSpec(
        diagram_id=diagram_id,
        diagram_name=diagram_id,
        axis="left-right",
        nodes=tuple(nodes),
        edges=edges,
        containers=(),
        flow_lines=(),
        title=f"{provider} access — {boundary_id} / {region}",
    )


def _edges_from_relationships(
    relationships: Sequence[Mapping[str, Any]] | None,
    node_ids: Iterable[str],
) -> tuple[EdgeSpec, ...]:
    """Turn a Relationship_Input list into ``EdgeSpec``s (design J4).

    Each relationship is a mapping ``{source, target, label}``. ``source`` /
    ``target`` are matched against a declared node id directly, or against the
    slug of a raw resource identity (so a caller may name a resource by its arn /
    id and still connect it). A relationship whose endpoints do not both resolve
    to a declared node is skipped — an edge is never dangled to a non-existent
    node (that would trip ``edge-endpoint``). No edge is invented: an empty /
    absent ``relationships`` yields no edges (Requirement 10.5). Edges are emitted
    in input order with stable ``e1``.. ids.
    """
    if not relationships:
        return ()
    ids = set(node_ids)
    edges: list[EdgeSpec] = []
    n = 0
    for rel in relationships:
        if not isinstance(rel, Mapping):
            continue
        source = _resolve_endpoint(rel.get("source"), ids)
        target = _resolve_endpoint(rel.get("target"), ids)
        if source is None or target is None or source == target:
            continue
        label = rel.get("label")
        marker = str(label) if label is not None and str(label) != "" else str(n + 1)
        n += 1
        trunk = str(rel.get("trunk") or "")
        edges.append(EdgeSpec(id=f"e{n}", source=source, target=target, marker=marker, trunk=trunk))
    return tuple(edges)


def _resolve_endpoint(value: Any, node_ids: set) -> str | None:
    """Resolve a relationship endpoint to a declared node id, or ``None``.

    Accepts the node id verbatim, or a raw resource identity whose slug is a
    declared node id (so a caller can name a resource by arn/id/name). Returns
    ``None`` when it resolves to no declared node.
    """
    if value is None:
        return None
    text = str(value)
    if text in node_ids:
        return text
    slug = _slug(text)
    if slug in node_ids:
        return slug
    return None
