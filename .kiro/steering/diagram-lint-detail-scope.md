---
inclusion: auto
name: diagram-lint-detail-scope
description: Detail for the scope-placement lint rule (global, regional and VPC-scoped services in the wrong boundary). Load when scope-placement fires.
---

# Diagram Lint Rule Detail: Scope Placement

Moved verbatim from `diagram-lint-detail-layout.md`. The authoritative table stays in `diagram-lint.md`.

- **`scope-placement` (WARNING/ERROR)** — *New in 1.11.0 (ITEM A).
  Geometry-enforced from the parsed model.* The geometry companion to the
  `layout()` SpecError. The engine already validates a node's **declared**
  `container` against its role scope (a regional/global node declaring a
  network-boundary container raises `SpecError` at `layout()` time); it does NOT
  catch a node that ends up **geometrically** inside the wrong boundary via
  layout / column packing with no (or a different) declared container — the gap
  the owner named (an AWS WAF wrongly inside a region; an external actor drawn
  inside the account). This rule closes it, modelled on `geometric-containment`
  (Theme 27): for each role-bearing node it computes the node's icon box, the set
  of Boundary containers that geometrically contain it (`_geom_inside`), and
  classifies each container's kind by its **style signature** against the
  per-provider `containers:` mapping — the same recognition `container-style`
  uses (R2-med-2; there is no `container_kinds` map). The five reason tokens
  (the fifth, `edge-service-in-subnet:<node>`, is a VPC-edge device — IGW / NAT /
  VPN / Transit gateway / egress-only IGW — drawn inside a PRIVATE `subnet`
  box, 1.13.0 E-EDGE; the device belongs at the VPC level, and a `public_subnet`
  is an allowed home because a NAT gateway in a public subnet is the canonical
  AWS pattern, so the rule is silent there):
  `global-in-region:<node>` (effective `global` inside a
  region/vpc/az/subnet boundary — a global/edge service must sit at the edge),
  `regional-in-vpc:<node>` (effective `regional` inside a vpc/az/subnet network
  boundary — a regional service stays outside the VPC), `vpc-scoped-outside-vpc:<node>`
  (effective `network` inside **no** network boundary — a VPC-scoped service must
  be inside the VPC), and `external-in-account:<node>` (an `external=1` node
  inside the account boundary; an external node OUTSIDE the account raises
  nothing — R2-2). **Effective scope** comes from the parsed model: a
  `scope=<network|regional|global>` style token (`effective_scope`'s override,
  round-tripped by the builder) else the node's role → `base.ROLE_SCOPE` (the
  role recovered from the node's `image=`/`resIcon=` icon reference via the
  committed `icon-index.json` reverse map, as `rule-engine-verify-icon` does); a
  node whose scope is not resolvable, or whose icon maps to roles that disagree
  on scope, is **not judged**, so the rule never invents a scope — the default
  that keeps the clean corpus inert except where it catches a real defect. A
  container whose style matches no declared `containers.*.style` is unrecognised
  and never classified. The **WAF** nuance lives entirely in the scope source:
  `ROLE_SCOPE["waf"]` stays `global` (WAF-on-CloudFront), so a default WAF drawn
  inside a region fires `global-in-region`; a WAF-on-ALB sets `scope=regional`
  and is allowed inside the region, firing `regional-in-vpc` only when drawn
  inside the VPC. ERROR on a network diagram (companion `diagram_type`
  network/infrastructure/deployment OR `diagram_class` landscape, via
  `_is_network_diagram`); WARNING otherwise. Lint-only — NOT in
  `geometry.rule_violations` / the solver oracle; it reports a placement defect
  the author fixes by moving the node to the correct scope tier.
  **Provider-aware role scope (1.13.0).** Before 1.13.0 the two
  provider-DEPENDENT cases (`regional-in-vpc`, `vpc-scoped-outside-vpc`) fired
  only from an explicit `scope=` token, because `ROLE_SCOPE` is provider-agnostic
  (Azure SQL DB is regional, AWS RDS VPC-scoped), so an S3
  bucket drawn inside a VPC linted clean. They now also fire from the node's
  ROLE when the diagram title names exactly one provider, judged against
  `profiles/service-scope.yaml` — the machine-readable form of the Service Scope
  tables in `provider-profiles.md`:

  | Provider | `network` (must be inside a drawn VPC) | `outside_vpc` (never inside a VPC) |
  | --- | --- | --- |
  | aws | compute_instance, managed_sql, cache, lb, direct_connect | object_store, message_queue, secrets_store, llm_platform |
  | azure | compute_instance, lb, direct_connect | managed_sql, object_store, message_queue, secrets_store, llm_platform |
  | gcp | compute_instance, managed_sql, direct_connect | serverless_fn, object_store, message_queue, secrets_store, llm_platform |
  | oci | compute_instance, managed_sql, lb, direct_connect | object_store, message_queue, secrets_store, llm_platform |

  Precision first: `serverless_fn` on aws / azure / oci (VPC attachment is
  optional), `file_system` (EFS sits correctly in the regional column) and
  `managed_k8s` (a cluster node is a regional control plane plus VPC workers)
  are not listed; `generic` and `kubernetes` have no row; a multi-cloud or unknown title
  is not role-judged; an icon that reverse-maps to several roles with
  disagreeing provider scope is not judged. An explicit `scope=` wins.

