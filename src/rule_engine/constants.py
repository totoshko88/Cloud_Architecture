"""Central constants and the single terminology source of truth.

This module removes the duplication called out in the architecture review
(REVIEW.md U1/U2/C1). It is the one place that declares:

- :data:`PROVIDERS` — the five Provider Profile ids.
- :data:`NEUTRAL_RESOURCE_TYPES` — the nine neutral resource types (kept in
  lockstep with ``schemas/inventory.schema.json``).
- :data:`CONTAINER_KINDS`, :data:`ICON_SOURCES` — small structural enums.
- :data:`BRAND_HEX` — the per-provider brand anchor color.

The shared secret-material vocabulary moved to :mod:`rule_engine.secret_safety`
in 1.7.0. ``SECRET_MARKERS`` / ``SECRET_CONTENT_MARKERS`` remain for one release
as deprecated aliases of ``secret_safety.CREDENTIAL_SUFFIXES``, served through
the module ``__getattr__`` (a :class:`DeprecationWarning` on access).

It also loads ``profiles/terminology.yaml`` — the authoritative machine-readable
neutral-concept → per-provider mapping (native label, native-type aliases, seed
icon metadata) — and exposes helpers so the contract, normalizer, and asset-seed
modules all READ from the same data instead of hard-coding their own tables.
Adding a provider is then a data edit in the YAML, not a core-code change.
"""

from __future__ import annotations

import functools
import warnings
from pathlib import Path
from typing import Any

import yaml

__all__ = [
    "PROVIDERS",
    "NEUTRAL_RESOURCE_TYPES",
    "DIAGRAM_ROLE_TYPES",
    "RESOURCE_TYPES",
    "EXTENDED_RESOURCE_TYPES",
    "DRAW_ROLES",
    "EXTERNAL_TYPE_PREFIX",
    "ROLE_ALIASES",
    "SOLUTION_TYPE_PREFIX",
    "is_solution_type",
    "is_external_type",
    "CONTAINER_KINDS",
    "NEUTRAL_CONTAINER_KINDS",
    "CROSS_CUTTING_CONTAINER_KINDS",
    "REQUIRED_CONTAINER_KINDS",
    "ICON_SOURCES",
    "BRAND_HEX",
    # TODO: drop these two stale exports; neither name is defined in this module.
    "SECRET_MARKERS",  # noqa: F822
    "SECRET_CONTENT_MARKERS",  # noqa: F822
    "ROOT_LAYER_ID",
    "is_boundary_container_style",
    "style_kind_token",
    "is_text_cell_style",
    "TERMINOLOGY_PATH",
    "load_terminology",
    "provider_labels",
    "native_aliases",
    "seed_icons",
]

# --------------------------------------------------------------------------- #
# Core enums
# --------------------------------------------------------------------------- #

#: The supported Provider Profiles. ``kubernetes`` (1.10.11) is an
#: orchestrator-platform profile, not a cloud account: its ``boundary`` is a
#: Cluster and its ``namespace`` leaf container holds workloads directly (see
#: :data:`CONTAINER_KINDS`). It carries the k8s brand blue ``#326CE5`` and the
#: official Kubernetes Icons Set (Apache-2.0 / CC-BY-4.0).
PROVIDERS: tuple[str, ...] = ("aws", "azure", "gcp", "oci", "generic", "kubernetes")

#: The nine neutral Normalized Resource Types (schemas/inventory.schema.json).
NEUTRAL_RESOURCE_TYPES: tuple[str, ...] = (
    "boundary",
    "network_boundary",
    "serverless_fn",
    "object_store",
    "managed_sql",
    "message_queue",
    "secrets_store",
    "managed_k8s",
    "llm_platform",
)

#: The seven diagram presentation roles beyond the nine neutral types. These are
#: how a node is *drawn* (its icon) for distinct services that are not first-class
#: inventory types; they are declared as roles in ``mappings/roles.yaml`` and, as
#: of 1.7.0 (design D4), also carry a native-type row in ``profiles/terminology.yaml``
#: so a collector can normalize them.
DIAGRAM_ROLE_TYPES: tuple[str, ...] = (
    "compute_instance",
    "file_system",
    "cdn",
    "dns",
    "waf",
    "lb",
    "cache",
)

#: The full 16-value resource-type vocabulary — the single source of truth for the
#: ``schemas/inventory.schema.json`` ``resource_type.enum`` and the
#: ``mappings/roles.yaml`` role set (a test asserts all three are the same set).
RESOURCE_TYPES: tuple[str, ...] = NEUTRAL_RESOURCE_TYPES + DIAGRAM_ROLE_TYPES

#: The extended draw roles: the five of 1.19.0 IaC phase 6 plus the 1.21.0 AWS widening below. They sit beside the 16-value
#: core, never inside it (the core stays the contract for collectors and the
#: terminology table). Each name is the AWS key that already exists in
#: ``mappings/roles.yaml`` and every ``mappings/<provider>-icons.yaml``, so the
#: icon resolver needs no new mechanism: ``dynamodb`` (NoSQL table: DynamoDB,
#: Cosmos DB), ``sns`` (pub/sub topic: SNS, Event Grid topic), ``api_gateway``
#: (API Gateway, API Management), ``ecs`` (container service: ECS cluster or
#: service, Container Apps / Instances) and ``step_functions`` (state machine).
#: ``schemas/inventory.schema.json`` ``resource_type.enum`` is
#: ``RESOURCE_TYPES`` plus this tuple (a test asserts it).
EXTENDED_RESOURCE_TYPES: tuple[str, ...] = (
    "dynamodb",
    "sns",
    "api_gateway",
    "ecs",
    "step_functions",
    # 1.21.0 (FB-FDE-5 / FB-FDE-11): AWS roles that already had an icon in
    # ``mappings/roles.yaml`` / ``aws-icons.yaml`` but were rejected by the schema
    # and ignored by ``rule-engine-reconcile`` (``bedrock_agentcore`` ... ``opensearch``),
    # plus six new AWS-only roles (``bedrock_guardrails`` ... ``trusted_advisor``).
    # One ``bedrock_agentcore`` role covers every AgentCore sub-service: the node
    # label names the sub-service.
    "bedrock_agentcore",
    "kms",
    "ecr",
    "cloudwatch",
    "cloudtrail",
    "vpc_endpoint",
    "iam",
    "opensearch",
    "bedrock_guardrails",
    "bedrock_kb",
    "security_hub",
    "resilience_hub",
    "devops_agent",
    "trusted_advisor",
    # 1.21.0 follow-up: ``mediaconvert`` / ``polly`` already had a roles.yaml row, an icon and a
    # ROLE_SCOPE entry (1.20.0) but no schema / reconcile / draw support. ``ops_agent`` is the
    # canonical name of AWS Ops Agent (formerly DevOps Agent); ``devops_agent`` stays accepted as
    # a backward-compatible alias (see ``ROLE_ALIASES``).
    "mediaconvert",
    "polly",
    "ops_agent",
    # FB-HM7: AWS AppConfig (feature flags / runtime configuration), a regional service.
    "appconfig",
    # 1.22.0 (FB-74, FB-76, FB-81, FB-86): provider-neutral roles for things that are not a cloud
    # service. Each has a glyph in the vendor-neutral General set of the AWS pack and a generic
    # draw.io stencil; there is deliberately no ``ROLE_SCOPE`` entry (they sit wherever the
    # author puts them, never judged against a network boundary).
    "server",
    "workstation",
    "application",
    "state_file",
    # 1.23.0 (FB-76, FB-79): neutral container and command roles, only where a pack glyph
    # exists (AWS Containers resource glyph, AWS CLI glyph). No ``ROLE_SCOPE`` entry, like the
    # 1.22.0 neutral roles.
    "container_runtime",
    "command",
    # 1.23.0 PR4 (roles batch 1): AWS services that had a glyph and a roles.yaml row but no
    # schema type or lane. ``sagemaker`` has no ``ROLE_SCOPE`` row (endpoints may be VPC-attached).
    "athena",
    "cognito",
    "eventbridge",
    "glue",
    "kinesis",
    "sagemaker",
    "guardduty",
    "config",
    "ssm",
    # 1.24.0 (roles batch 2). ``fargate`` and ``aurora`` are their own roles, not aliases.
    "acm",
    "network_firewall",
    "neptune",
    "batch",
    "aurora",
    "fargate",
    # 1.25.0: VPC-edge link to on-premises (ROLE_SCOPE network, lane router).
    "direct_connect",
    # 1.25.0: organization-level service, drawn as a node outside the account (ROLE_SCOPE global).
    "organizations",
)

#: Role aliases: ``alias -> canonical``. Both names are valid ``resource_type`` values and
#: resolve to the same glyph; the canonical name is the one new specs should use. AWS renamed
#: DevOps Agent to Ops Agent; icon pack 07312026 still ships only the DevOps Agent glyph.
ROLE_ALIASES: dict[str, str] = {"devops_agent": "ops_agent"}

#: Every role ``rule-engine-draw`` and ``rule-engine-ingest`` can place on a canvas.
DRAW_ROLES: tuple[str, ...] = RESOURCE_TYPES + EXTENDED_RESOURCE_TYPES

#: 1.21.0 (FB-FDE-5): an external actor (user, IdP, Git host, CI/CD, data source) is
#: not infrastructure and has no role. Its ``resource_type`` is any ``external_<name>``;
#: the schema accepts the pattern, and ``rule-engine-reconcile`` counts such a
#: resource as an external actor, not as a role-less (invisible) resource.
EXTERNAL_TYPE_PREFIX = "external_"


def is_external_type(resource_type: object) -> bool:
    """True for an ``external_<name>`` resource type (an untyped, role-less actor)."""
    return (
        isinstance(resource_type, str)
        and resource_type.startswith(EXTERNAL_TYPE_PREFIX)
        and len(resource_type) > len(EXTERNAL_TYPE_PREFIX)
    )


#: 1.21.0 follow-up: a ``solution_<name>`` resource (``solution_agent``, ``solution_code``,
#: ``solution_workflow``) is a logical design-time component of the owner's solution, not an AWS
#: service. Like ``external_<name>`` it is untyped by design: the schema accepts the pattern and
#: ``rule-engine-reconcile`` counts it apart from role-less resources. The node glyph comes from
#: the builder's explicit icon, never from a role.
SOLUTION_TYPE_PREFIX = "solution_"


def is_solution_type(resource_type: object) -> bool:
    """True for a ``solution_<name>`` resource type (an untyped design-time component)."""
    return (
        isinstance(resource_type, str)
        and resource_type.startswith(SOLUTION_TYPE_PREFIX)
        and len(resource_type) > len(SOLUTION_TYPE_PREFIX)
    )


#: The two structural container kinds.
#: Container kinds a mapping's ``containers`` table may declare. The first two
#: are the canonical pair every profile must provide (Requirement 2 AC6); the
#: remaining four are OPTIONAL nested-level styles used by the OCI profile to
#: express the official v24.2 palette (Compartment ⊃ Region/VCN ⊃ Availability
#: Domain ⊃ Fault Domain, plus Subnet). A profile that omits them keeps the
#: two-kind behaviour — ``draw_cli._container_style`` falls back to
#: ``network_boundary`` for an ``az`` when no level-specific style exists.
CONTAINER_KINDS: tuple[str, ...] = (
    "boundary",
    "network_boundary",
    "region",
    "availability_domain",
    "fault_domain",
    "subnet",
    # 1.10.3 (D19): AWS draws public and private subnets as two distinct
    # official group boxes, and an on-premises estate as "Corporate data center".
    "public_subnet",
    "on_premises",
    # 1.10.10 (Theme 20/7): a peer AWS account or a peer cloud (Azure/GCP/Atlas)
    # drawn as a DISJOINT SIBLING boundary OUTSIDE the primary account, holding
    # its own child nodes. A LEAF boundary (nodes are members directly), unlike
    # the primary `account` envelope which nests region/vpc/az.
    "peer_account",
    "external_cloud",
    # 1.10.11 (kubernetes profile): a Kubernetes Namespace drawn as a LEAF
    # boundary that holds workloads (deployments / pods / services) directly,
    # nested inside the Cluster `boundary`. Like `peer_account`, nodes are
    # members directly (not via a nested region/vpc), so it reuses the
    # sibling-leaf-boundary placement + bottom-up sizing added in 1.10.10.
    "namespace",
    # 1.11.0 WS6 (network diagram type): a Security Group drawn as a LEAF
    # boundary — a dashed rectangle whose member nodes nest directly inside it,
    # like `namespace`. It is a boundary-ONLY kind: there is no `security_group`
    # node glyph (a SG is a scope, not a service). Default-inert: no shipped
    # golden declares it, so every golden `.drawio` stays byte-identical.
    "security_group",
    # 1.11.0 WS7 (access diagram type): a Trust Boundary drawn as a LEAF
    # boundary — the account / identity-provider / federation perimeter an
    # access diagram groups principals inside, like `security_group`. A
    # boundary-ONLY kind (a trust perimeter is a scope, not a service node).
    # Default-inert: no shipped golden declares it.
    "trust_boundary",
    # 1.13.0 item 15d: a neutral "edge lane" drawn as a caption-only dashed-grey
    # LEAF boundary that groups the global/edge nodes (user / cdn / waf / dns)
    # sitting ABOVE the account, so an edge lane reads as a labelled band rather
    # than free-floating icons. A boundary-ONLY kind (no `edge_lane` node glyph);
    # its members are treated as external (no scope judgement) and are exempt
    # from the container-padding vertical spill. Default-inert: no shipped golden
    # declares it, so every golden `.drawio` stays byte-identical.
    "edge_lane",
    # 1.19.0 (FB-08): the outer "AWS Cloud" group that encloses accounts. A
    # boundary-ONLY kind declared by the aws profile only.
    "aws_cloud",
    # 1.22.0 (course feedback FB-22 / FB-32 / FB-50): grouping kinds. All are
    # opt-in leaf-style boundaries drawn through ``Boundary.container_kind`` /
    # ``diagram_layout.container_style``; no shipped golden declares them.
    # ``auto_scaling_group`` (aws) is a CROSS-CUTTING box: it may span several
    # availability-zone boxes, so ``container-overlap`` does not judge it.
    # ``org_root`` / ``org_unit`` are the AWS Organizations root and an OU;
    # ``management_group`` / ``resource_group`` are the Azure equivalents.
    "auto_scaling_group",
    "org_root",
    "org_unit",
    "management_group",
    "resource_group",
)

#: Container kinds that cut ACROSS siblings (1.22.0): an Auto Scaling group spans
#: the AZ boxes it launches into, so a partial overlap with a sibling AZ box is
#: the intended picture, not a ``container-overlap`` defect.
CROSS_CUTTING_CONTAINER_KINDS: frozenset[str] = frozenset({"auto_scaling_group"})

#: Provider-neutral container kinds (1.20.0, opt-in; FB-23): a ``kind=lane`` /
#: ``kind=panel`` token marks a dashed box as a plain lane or panel. It is a
#: container (nodes nest in it) but belongs to no provider: ``container-style``
#: never judges its colours and no scope category is read from it. Not in
#: :data:`CONTAINER_KINDS`, because no profile declares a style for it.
NEUTRAL_CONTAINER_KINDS: tuple[str, ...] = ("lane", "panel")

#: The two container kinds EVERY profile must declare (Requirement 2 AC6). The
#: remaining members of :data:`CONTAINER_KINDS` are optional nested-level styles.
REQUIRED_CONTAINER_KINDS: tuple[str, ...] = ("boundary", "network_boundary")

#: Accepted values for a mapping's top-level ``icon_source`` field.
ICON_SOURCES: tuple[str, ...] = ("builtin", "custom")

# --------------------------------------------------------------------------- #
# Shared secret-material vocabulary — moved to ``secret_safety`` (1.7.0, R3)
# --------------------------------------------------------------------------- #
#
# The secret vocabulary now lives in :mod:`rule_engine.secret_safety`, the single
# home for the Collector, Normalizer and Linter (design §5). The two names this
# module used to export — ``SECRET_MARKERS`` (broad key-name list) and
# ``SECRET_CONTENT_MARKERS`` (narrow content list) — are kept for one release as
# deprecated aliases of :data:`secret_safety.CREDENTIAL_SUFFIXES`, served through
# the module ``__getattr__`` below so that touching either name emits a
# :class:`DeprecationWarning`. New code imports from ``secret_safety`` directly.


def __getattr__(name: str) -> Any:  # noqa: D401 (module-level deprecation shim)
    """Re-export the removed secret vocabularies from ``secret_safety``.

    ``SECRET_MARKERS`` and ``SECRET_CONTENT_MARKERS`` were removed in 1.7.0; both
    now resolve to :data:`secret_safety.CREDENTIAL_SUFFIXES` and raise a
    :class:`DeprecationWarning` on access. Any other unknown attribute raises the
    usual :class:`AttributeError`.
    """
    if name in ("SECRET_MARKERS", "SECRET_CONTENT_MARKERS"):
        warnings.warn(
            f"constants.{name} is deprecated; import "
            "rule_engine.secret_safety.CREDENTIAL_SUFFIXES instead",
            DeprecationWarning,
            stacklevel=2,
        )
        from rule_engine import secret_safety

        return secret_safety.CREDENTIAL_SUFFIXES
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# --------------------------------------------------------------------------- #
# Terminology source of truth (C1)
# --------------------------------------------------------------------------- #


def _resolve_terminology_path() -> Path:
    """Locate ``profiles/terminology.yaml`` for both the repo and installed cases.

    Resolution order (first that exists):
      1. the repo root — ``src/rule_engine/constants.py`` -> parents[2] -> root,
         the dev/checkout case;
      2. the payload bundled inside the installed package
         (``rule_engine/_bootstrap/profiles/terminology.yaml``, staged by
         ``build_backend.py``) — present in every pip / Kiro-Power install, so
         the CLIs work with no repo checkout;
      3. the current working directory's ``profiles/`` — a bootstrapped
         workspace.

    Falls back to the repo-root path (even if absent) so the eventual
    ``FileNotFoundError`` names the expected location.
    """
    here = Path(__file__).resolve()
    repo_root = here.parents[2] / "profiles" / "terminology.yaml"
    bundled = here.parent / "_bootstrap" / "profiles" / "terminology.yaml"
    cwd = Path.cwd() / "profiles" / "terminology.yaml"
    for candidate in (repo_root, bundled, cwd):
        if candidate.is_file():
            return candidate
    return repo_root


#: profiles/terminology.yaml — the terminology source of truth. Resolved from the
#: repo root (dev), the bundled package payload (pip/Power install), or the CWD
#: (bootstrapped workspace), so the engine loads it in every install shape.
TERMINOLOGY_PATH: Path = _resolve_terminology_path()


def resolve_profile_file(name: str) -> Path:
    """Locate ``profiles/<name>`` with :func:`_resolve_terminology_path`'s order
    (repo root, bundled payload, CWD); falls back to the repo-root path."""
    here = Path(__file__).resolve()
    repo_root = here.parents[2] / "profiles" / name
    for candidate in (
        repo_root,
        here.parent / "_bootstrap" / "profiles" / name,
        Path.cwd() / "profiles" / name,
    ):
        if candidate.is_file():
            return candidate
    return repo_root


def resolve_bundled_dir(name: str) -> Path:
    """Locate a bundled data directory (``mappings`` / ``schemas``) in any install.

    Same resolution order as :func:`_resolve_terminology_path`, for the data
    dirs the icon resolver and schema loader read: the repo root (dev), the
    package payload bundled by ``build_backend`` (pip / Kiro-Power install), then
    the CWD (a bootstrapped workspace). Falls back to the repo-root path so a
    later "not found" names the expected location. This is the single home for
    the repo→bundle→cwd lookup so ``icon_resolver`` and ``schema`` do not each
    re-hard-code ``parents[2]`` (which broke icon/schema resolution in a
    repo-less install).
    """
    here = Path(__file__).resolve()
    for candidate in (
        here.parents[2] / name,  # repo checkout
        here.parent / "_bootstrap" / name,  # bundled package payload
        Path.cwd() / name,  # bootstrapped workspace
    ):
        if candidate.is_dir():
            return candidate
    return here.parents[2] / name


@functools.lru_cache(maxsize=1)
def load_terminology() -> dict[str, Any]:
    """Load and cache ``profiles/terminology.yaml``.

    Raises :class:`FileNotFoundError` if the file is missing (it is required —
    the core cannot function without the terminology source of truth).
    """
    with open(TERMINOLOGY_PATH, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict) or "resources" not in data:
        raise ValueError(f"{TERMINOLOGY_PATH} is not a valid terminology file")
    return data


@functools.lru_cache(maxsize=1)
def _brand_hex_from_terminology() -> dict[str, str]:
    data = load_terminology()
    return dict(data.get("brand_hex") or {})


#: Per-provider brand anchor hex. Sourced from the terminology file; falls back
#: to the built-in defaults if the file omits an entry.
BRAND_HEX: dict[str, str] = {
    "aws": "#232F3E",
    "azure": "#0078D4",
    "gcp": "#4285F4",
    "oci": "#F80000",
    "generic": "#FFFFFF",
    **_brand_hex_from_terminology(),
}


# --------------------------------------------------------------------------- #
# Shared .drawio cell classification (single home so cli + geometry agree)
# --------------------------------------------------------------------------- #

#: The draw.io root layer cell id. A vertex parented here (or to a boundary
#: container) is a top-level diagram node; a vertex parented to another node is
#: that node's internal glyph geometry.
ROOT_LAYER_ID = "1"


#: Id prefix of the overlay RING cell ``diagram_layout`` draws around a node
#: carrying an overlay term (``standby`` / ``supporting`` / ``unconfirmed``,
#: 1.13.0). The ring is the overlay's visible shape channel — never a node, a
#: Boundary container or a service vertex — so every parser skips it by id.
OVERLAY_RING_PREFIX = "overlayring-"


def is_overlay_ring(cell_id: str) -> bool:
    """True for an overlay ring cell (:data:`OVERLAY_RING_PREFIX`)."""
    return (cell_id or "").startswith(OVERLAY_RING_PREFIX)


#: Id prefix of the role badge cell ``build_diagram`` draws on a look-alike
#: glyph (1.14.0, RE-FB-002). Like the overlay ring it decorates a node and is
#: never a node, a text box, a Boundary container or a service vertex.
ROLE_BADGE_PREFIX = "rolebadge-"

#: Id prefix of an "attached to" tag cell (``Node.attachments``, 1.22.0, FB-117):
#: a small tag on a node's corner naming a policy or service attached to it
#: (WAF on an ALB). A decoration like the ring and the role badge.
ATTACHMENT_PREFIX = "attach-"

#: Id prefixes of the marker badges ``Node.markers`` / ``Boundary.markers``
#: draw (1.22.0, FB-41/57/63): a small letter or number disc on a node's or a
#: container's corner. Decorations like the ring and the role badge; the id is
#: ``<prefix><owner id>-<index>``.
NODE_MARKER_PREFIX = "nodemarker-"
BOX_MARKER_PREFIX = "boxmarker-"
MARKER_PREFIXES = (NODE_MARKER_PREFIX, BOX_MARKER_PREFIX)

#: Every node-decoration id prefix every parser skips.
NODE_DECORATION_PREFIXES = (
    OVERLAY_RING_PREFIX,
    ROLE_BADGE_PREFIX,
    ATTACHMENT_PREFIX,
    *MARKER_PREFIXES,
)


def is_node_decoration(cell_id: str) -> bool:
    """True for a cell that decorates a node (an overlay ring or a role badge)."""
    return (cell_id or "").startswith(NODE_DECORATION_PREFIXES)


def style_kind_token(style: str) -> str:
    """Return the value of a ``kind=<k>`` style token, or ``""`` when absent."""
    for tok in (style or "").split(";"):
        if tok.startswith("kind="):
            return tok[5:].strip()
    return ""


def is_boundary_container_style(cell_id: str, style: str) -> bool:
    """Return True when a vertex is a Boundary / Network-Boundary container.

    Shared by ``cli._parse_drawio`` (node counting) and
    ``geometry.build_geometry`` (layout checks) so the container-detection rule
    (REVIEW.md C4) cannot drift between the two. A vertex is a container when:

    * its id starts with the conventional ``boundary`` prefix; or
    * it is a dashed borderless rectangle (generic/oci/gcp boundary style,
      ``dashed=1`` + ``fillColor=none``); or
    * it is an AWS-style group container — a group/``container=1`` style that
      names a ``group_*`` container icon or ``grIcon=`` (e.g.
      ``shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.group_account;dashed=0``).

    A group-styled cell that merely hosts embedded glyph geometry (an OCI node
    container) is NOT a boundary — it names no ``group_``/``grIcon=`` — and is
    handled as an ordinary top-level node.

    **v1.6.0.** The dashed-borderless test is restricted to **non-group** cells,
    which is what the paragraph above always intended but the implementation did
    not enforce: the OCI node container is a transparent ``group`` carrying
    ``fillColor=none``, so the moment anything added ``dashed=1`` to it (the
    ``standby`` overlay's shape channel) it satisfied the dashed-borderless test
    and every OCI standby node was reclassified as a *boundary*. Its embedded
    glyph sub-cells were then promoted to top-level nodes, which cascaded into
    ``node-quote`` and ``container-padding`` ERRORs on an otherwise valid diagram.
    A group cell is therefore a boundary only when it names a ``group_`` /
    ``grIcon=`` container icon.

    **1.19.0.** A style carrying an explicit ``kind=<k>`` token naming a member
    of :data:`CONTAINER_KINDS` is a container whatever its id. Six declared
    container styles (azure ``availability_domain`` / ``subnet``, gcp
    ``availability_domain``, oci ``region`` / ``availability_domain`` /
    ``fault_domain``) are neither dashed-borderless nor group-styled, so without
    the token they were read as nodes under any id not starting ``boundary``.
    No node style carries a ``kind=`` token.
    """
    if is_node_decoration(cell_id):
        # 1.13.0: an overlay ring is a dashed borderless rectangle by design,
        # but it outlines a node; it is never a Boundary.
        return False
    if style_kind_token(style) in (*CONTAINER_KINDS, *NEUTRAL_CONTAINER_KINDS):
        return True
    low = (style or "").lower()
    is_group = "group" in low or "container=1" in low
    is_dashed = "dashed=1" in low and "fillcolor=none" in low
    is_boundary_group = is_group and ("group_" in low or "gricon=" in low)
    if is_group:
        # A group is a boundary only via its container icon, never via a dashed
        # borderless outline (which a transparent node-hosting group also has).
        return (cell_id or "").startswith("boundary") or is_boundary_group
    return (cell_id or "").startswith("boundary") or is_dashed


def is_text_cell_style(style: str) -> bool:
    """Return True when a cell is a text/label cell (title, legend, free text)."""
    low = (style or "").lower()
    return low.startswith("text;") or "text;" in low or low.strip() == "text"


def provider_labels() -> dict[str, dict[str, str]]:
    """Return ``{neutral_type -> {provider -> native label}}`` from the source."""
    data = load_terminology()
    out: dict[str, dict[str, str]] = {}
    for rtype, per_provider in data["resources"].items():
        out[rtype] = {prov: str(spec.get("label", rtype)) for prov, spec in per_provider.items()}
    return out


def native_aliases() -> dict[str, dict[str, tuple[str, ...]]]:
    """Return ``{neutral_type -> {provider -> (native alias, ...)}}``."""
    data = load_terminology()
    out: dict[str, dict[str, tuple[str, ...]]] = {}
    for rtype, per_provider in data["resources"].items():
        out[rtype] = {
            prov: tuple(str(a) for a in (spec.get("aliases") or ()))
            for prov, spec in per_provider.items()
        }
    return out


def seed_icons() -> dict[str, dict[str, tuple[str, str, str]]]:
    """Return ``{provider -> {neutral_type -> (icon_id, name, brand_hex)}}``.

    Only providers/types that declare an ``icon`` block contribute (the
    ``generic`` profile has no vendor icon).
    """
    data = load_terminology()
    out: dict[str, dict[str, tuple[str, str, str]]] = {p: {} for p in PROVIDERS}
    for rtype, per_provider in data["resources"].items():
        for prov, spec in per_provider.items():
            icon = spec.get("icon")
            if not icon:
                continue
            out.setdefault(prov, {})[rtype] = (
                str(icon["id"]),
                str(icon["name"]),
                str(icon["hex"]),
            )
    # Drop providers with no icons (e.g. generic) to mirror the previous _SEED.
    return {p: rows for p, rows in out.items() if rows}
