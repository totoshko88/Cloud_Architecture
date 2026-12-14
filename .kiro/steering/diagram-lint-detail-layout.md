---
inclusion: auto
name: diagram-lint-detail-layout
description: Detail for container, padding, caption, legend placement, scope placement, text and grid lint rules. Load when one of these rules fires.
---

# Diagram Lint Rule Detail: Container, Layout and Text Rules

This file holds the `### Rule Detail` bullets for one family of rules. The authoritative
rule table, severities and class escalations stay in `diagram-lint.md`; the bullets below
are moved verbatim from its former `### Rule Detail` section. Sibling files:
`diagram-lint-detail-routing.md`, `diagram-lint-detail-layout.md`,
`diagram-lint-detail-content.md`.

- **`node-count` (ERROR/WARNING)** — Count the nodes in the diagram; the
  threshold and severity depend on the diagram **class** (see *Diagram Class*
  below). For a **`flow`** diagram (the default): more than 12 nodes is an ERROR
  — split it so each holds at most 12 nodes, with an index document referencing
  each split. The 12-node cap also applies to cross-cloud composition diagrams.
  For a **`landscape`** diagram (as-built / inventory): the cap is relaxed —
  more than 30 nodes is a WARNING and more than 50 nodes is an ERROR — because a
  landscape's job is completeness on one canvas, and readability is instead held
  by the raised container-padding rule, the geometry rules, and the mandatory
  summary cross-link.

- **`container-style` (ERROR)** — *New in 1.10.7. Geometry-enforced.* A
  Boundary / Network Boundary must be drawn in the style its provider declares in
  `containers.*.style` of `mappings/<provider>-icons.yaml`. The provider is the
  title cell's first token; a title that names none (`multicloud …`) is judged
  against all five profiles. Recognition, per drawn container: a style carrying
  `grIcon=` is an AWS group, matched to every `aws` container kind whose declared
  style names the same `grIcon` (narrowed by equal `fillColor` when several share
  one — the private and public subnet groups); any other style is matched by its
  **shape signature** — equal `shape`, `image`, `rounded`, `dashed`,
  `fillColor`, `dashPattern`, `strokeWidth`, `align` and `verticalAlign` (an
  absent token equals only an absent token). The line and caption tokens are
  part of the signature so a plain dashed borderless rectangle — a bespoke
  functional group such as `Ingest` — is not taken for a declared kind (AWS's
  zone box is just `rounded=0;dashed=1;fillColor=none` plus its caption
  alignment). A cell carrying an `overlay=` token
  (`spec-required-not-deployed`, `standby`, …) is an overlay marker, not a
  Boundary, and is never judged. A container that
  matches **no** declared kind is **unrecognised and skipped**: the rule judges
  colour, not invention, so a bespoke box never trips it. A recognised container
  passes when ANY candidate's declared `strokeColor` and `fontColor` (only the
  tokens the declared style defines; hex compared case-insensitively) equal the
  drawn ones; otherwise the reason names the closest candidate (fewest
  differing colour tokens, first on a tie), e.g.
  `aws.boundary:strokeColor expected #CD2264 got #232F3E; fontColor expected
  #CD2264 got #232F3E`. This is the gate the 1.10.0 quick run lacked: its AWS
  account box was painted with the provider **brand anchor** `#232F3E` (the
  node/General-icon colour `resolve_icon` returns as `brand_hex`), which is never a
  container colour (provider-profiles → *Brand Palette*). ERROR on both classes.
  Recognition is precision-first: a hand-authored box whose `dashPattern` /
  `strokeWidth` / `align` / `verticalAlign` differ from the declared style is
  unrecognised and not judged (the pre-restyle generic/01 boxes are an example);
  AWS groups are recognised by `grIcon` and are unaffected.


- **`container-style-unrecognised` (ERROR)** — *Parse-enforced.* A box recoloured by a style override can lose every container signature (id prefix, `kind=<k>`, AWS group icon, dashed borderless), so it parses as a node and its members as top-level nodes. The rule reports each non-container vertex that owns a labelled child by `parent=`. An OCI glyph group (unlabelled children) and a text cell are exempt; a member with an empty label is not counted. `build_diagram` prevents it by adding `kind=<container kind>` (from `Boundary.container_kind`, else from `Boundary.kind`) to an overridden style that would not be recognised; recognised styles are emitted unchanged.
- **`node-marker` (WARNING)** — *Parse-enforced, 1.22.0.* A node or container marker (`nodemarker-<node>-<i>` / `boxmarker-<box>-<i>` decoration cells, skipped by every parser like the role badge) is judged on its text. Three reasons, one hit each, offenders the marker cell ids: `too-long:<m,...>` (more than `MARKER_MAX_CHARS` = 4 characters, the disc is sized for that), `duplicate:<m,...>` (one text on two cells, or a number an edge also carries as its marker, which would read as one step drawn twice), `undocumented:<m,...>` (no Flow line numbering the step, no Legend or Flow line opening with `<m>.`, `<m>)`, `<m>:` or `<m> =`; skipped when neither the Flow nor the Legend was parsed). `flow-step-undrawn` counts a numeric node or container marker as the drawing of its step, so a step that is a node property (the start of a journey with no incoming edge) needs no `(not drawn)`. WARNING on both classes. Diagrams with no marker are unaffected.
- **`node-connectivity` (WARNING)** — *Topology-enforced from the parsed model.*
  A role-bearing node drawn with **zero incident edges** tells the reader nothing
  about how it participates; when most of the nodes float, the picture has stopped
  being an architecture and become an inventory listing. This was the headline
  finding of the 2026-09-25 audit: each of the four HA landscape examples drew
  **34 nodes joined by 12 edges, leaving 20 entirely unconnected** — the same 20
  ids on all four providers, since they share one spec. The rule is pure topology
  (node ids minus the union of edge endpoints), so it is cheap and independent of
  layout. Two categories are legitimately exempt: **Boundary containers** and text
  cells (already not nodes), and **overlay-marked nodes** — a node carrying
  `overlay=<term>` (e.g. a `standby` passive peer) is *declaring* why it has no
  edges, double-encoded and documented in the Legend, which is the sanctioned way
  to draw a symmetric mirror tier without duplicating every edge into it.
  **1.10.12 (WS5, C13):** an ops / observability service (monitoring, CI state,
  a config store) marked `overlay=supporting` is the sanctioned exemption for a
  node that supports the workload but is not a step of its data flow; it is
  the honest alternative to fabricating an edge chain to satisfy this rule.
  WARNING on both classes: it surfaces the defect without blocking publication,
  because "connected enough" is a judgement the author makes.

- **`legend-placement` (WARNING/ERROR)** — *Geometry-enforced.* The `Flow` and `Legend`
  blocks live in the **right margin**, their left edge at least one grid step past
  the outermost container's right edge, clear of every Boundary box
  (diagram-standards → *Reserve the right margin for Flow/Legend*). Two reasons
  are reported: `left-of-diagram-body` (the box does not clear the outermost
  container) and `overlaps-<container-id>` (the box is drawn on top of a
  boundary). Nothing enforced this before v1.6.0, and it showed: a clean-room
  install produced an otherwise-clean AWS diagram with **both blocks stacked in
  the left margin below the external user**, while every shipped golden — built
  through the shared builder — puts them on the right. The rule is the difference
  between a convention the builder happens to follow and one a hand-authoring
  agent must follow too. Only cells whose first line is exactly `Flow` or `Legend`
  are judged (an arbitrary note box is not the furniture), and a diagram with no
  Boundary container skips the two container reasons: there is no body to
  reserve a margin against. **A third reason, `overlaps-node-<id>` (1.10.7):** the
  box intersects a node's icon or its caption rectangle (caption-width, 7.0px/char,
  the `edge-crosses-label` estimator). This is an **ERROR on both classes**,
  because a hidden node is a correctness failure, not a placement nit, and it is
  checked even when the diagram has no container. The case that added it: the
  1.10.7 quick summary placed an external consumer right of the account and the
  Flow box was drawn over it. Neither container reason could see that,
  `node-overlap` skips text cells, and `edge-crosses-legend` fires only when an
  edge runs through the box. The layout engine now places the boxes past every
  node footprint too (`layout.repair.place_legend_for`); a hand-authored diagram
  must do the same. **Below-body mode (1.10.12 WS6):** a wide-and-short diagram may
  put both boxes in one block BELOW the body, left-aligned with it
  (`diagram_layout.theme43_legend_placement`, Mode B). A box whose top sits at
  least one grid step below every container and every node footprint (icon +
  caption) is in that mode: `left-of-diagram-body` and `overlaps-<container-id>`
  do not apply to it, `overlaps-node-<id>` still does.

- **`container-caption-overflow` (WARNING/ERROR)** — *New in 1.10.12 (WS6, C4).
  Geometry-enforced.* A container is sized from its children, so a one-node VPC
  under a long caption (`se vpc-05cd5663a70d3a65c (192.168.128.0/20)`, SEP 03 /
  09) was 138px wide under a 335px caption and the text printed across the next
  column's icon and name. The caption's need is its longest line x 7.0px/char
  (the conservative 12px estimator the caption checks share) plus the style's
  `spacingLeft` + `spacingRight` + 2 x `spacing` (draw.io default 2); a need above
  the box width is `caption-overflow:+<px>` (WARNING). The text is located where
  draw.io draws it (`align`, the spacings) and NOT capped at the box: when the
  part outside the box intersects a node's icon or caption rectangle the hit is
  `caption-overprints-node:+<px>`, an **ERROR on both classes** (a name printed
  over another name is unreadable, not a style nit). The engine sizes every
  container it lays out to its caption (`layout.place.fit_container_captions`)
  and the shared builder grows a hand-placed boundary into free space or wraps
  its caption onto two lines (`diagram_layout.fit_boundary_captions`), so the
  rule bites on hand-authored geometry. The `capovf` column of
  `scripts/canvas_metrics.py` uses the same need.

- **`sibling-size-uniformity` (WARNING)** — *New in 1.10.12 (WS6, C8).
  Geometry-enforced.* diagram-standards: sibling containers in one column share a
  left edge and a width, in one row a top and a height, and a sibling group uses
  one slot pitch, so bands with the same slot count are identical. Siblings are
  containers with the same tightest enclosing container (or none). They are
  compared only when aligned (left edges, or tops, within one grid step), and only
  with siblings holding the same number of slots along the compared axis: node
  COLUMNS for a width, node ROWS for a height (distinct node x / y within one grid
  step), so a two-node stack is never compared with a two-node row. A spread
  above one grid step is a finding. The case that added it: SEP 09's three-node
  external bands measured 618, 660 and 618 because each was sized from its own
  caption footprint. Advisory on both classes.

- **`container-padding` `caption-outside-container` (1.13.0).** A member
  node (its icon inside the container) whose caption, at its real text width,
  runs past the left/right border of the tightest container holding the icon
  prints its name across the frame — reported as a second hit, reason
  `caption-outside-container`, offenders the node then the container (ERROR on
  `landscape` like every padding finding). Fix it in the spec (a shorter or
  wrapped label, a wider box), never by weakening the rule. The vertical-spill
  test skips an `external=1` node or a node whose scope (token, else role) is
  `global` (review E5): an edge service drawn above the account is not a spilled
  tier.

- **`container-padding` (WARNING)** — *Geometry-enforced from the parsed `.drawio` model* (a node's absolute box is measured against each container box). A Boundary or Network Boundary container must keep
  at least one grid step of padding between its border and every child node, and between
  a nested container and its parent. A node placed flush against or straddling a
  container border is a WARNING. **The nested container-in-container case is now
  geometry-enforced (v1.5.2):** each child boundary is measured against its
  **tightest** enclosing parent, with the four side gaps measured symmetrically
  against the same one-grid-step floor a node gets. A child sharing an edge
  exactly with its parent (`right == right`) reads as inside-with-zero-padding —
  a finding — not as a disjoint sibling. Before v1.5.2 this check measured only
  nodes-in-containers, so a VPC boundary sharing an edge with its Account
  boundary linted clean; that gap is closed. **A node spilled past a
  container's top/bottom border is now caught too (v1.5.3):** the pre-1.5.3
  check recognised only a node fully *inside* a container (pad measured) or one
  *straddling* it on **both** axes. A node sharing the container's x-band but
  drawn entirely *below* (or above) its border overlapped on one axis only, so
  it was neither inside nor a straddle and linted clean — the EC2-az-c / S3
  "fell below the VPC" defect. Spill detection is deliberately narrow to avoid
  false positives: it fires only for an **orphaned** node (housed by no
  container), whose projection is **fully within** the container's x-band, that
  has slid at most one row-step (`160`) past the top/bottom border. **Horizontal**
  spill is intentionally not flagged, because an external actor sits to the left
  of the boundary by design.
  **Class-aware:** for a `landscape` diagram this is
  raised to an **ERROR**, because nested labelled containers are the primary
  device that keeps a large as-built legible, so a padding defect must block
  publication rather than merely warn.

- **`container-padding` `node-caption-over-container-caption` (FB-HM-4).** A node's caption, at its real text width, overlaps the text of a top-aligned container caption: the node footprint straddles the container's top edge and two names print over each other. The generic `padding` hit says only that the node straddles; this reason says what the reader sees. A WARNING on both classes (the `landscape` ERROR escalation of `container-padding` does not apply to this reason), offenders = the node(s) and container(s). Placement is unchanged; a placement fix and an escalation to ERROR are separate changes.

- **`container-dead-space` (WARNING)** — *Geometry-enforced from the parsed
  `.drawio` model.* The **mirror** of `container-padding`: where padding checks
  the *minimum* clearance a Boundary container leaves its children, this checks
  the *maximum* slack — a container sized far larger than its children
  legitimately demand. For each Boundary container the rule measures

      ratio = container_area / Σ(direct-child footprint grown by one pad on all four sides)

  where a **direct child** is a node or nested container whose *tightest*
  enclosing container is this one (the same attribution
  `container-padding` uses, so a node inside a nested AZ counts against the AZ
  and the VPC counts the AZ as its child), a node's demand is its **footprint**
  (icon + label band, ~30px) and a nested container's demand is its own box,
  each grown by the mandated `CONTAINER_PAD` (30) on all four sides. A ratio near
  `1.0` means packed to the mandated minimum; a large ratio means the container
  is mostly empty around its children. The threshold is the calibrated
  `DEAD_SPACE_RATIO` = **5.0**, *measured across the shipped corpus first*: the
  57 shipped containers' sparsest legitimate tier packs at ~4.536, so 5.0 sits
  above it with headroom and **0 of 57 shipped containers flag** (Property 5).
  **Outer Boundary (1.10.7):** a container no other container encloses — the
  Account / Subscription / Project box, or the region boxes of a diagram that
  draws no account — is judged at the tighter `OUTER_DEAD_SPACE_RATIO` = **2.5**
  (reason `outer-dead-space`), because it is the box the reader sees first and a
  large empty zone in it suggests missing content. Calibrated the same way: the
  sparsest top-level corpus container is the HA summary region box at 2.08,
  account boxes peak at 1.36 (oci/01), while the 1.10.0 quick account boxes that
  shipped with a large dead zone measured 4.04 and 3.71 — under the old 5.0, which
  is why they linted clean. A
  container **with no direct children is skipped** — a childless container is not
  "dead space around children", and the ratio would divide by zero. The rule is
  **advisory: a WARNING on both classes** — it is *not* escalated to ERROR for
  `landscape` (unlike `container-padding`), because a container sized generously
  is a quality concern, not a correctness failure. Like every WARNING it **never
  blocks publication on its own**; it only surfaces the defect so an author can
  tighten the container. Diagrams whose containers hug their children are
  unaffected. (placement-and-gates Part C.)

- **`container-overlap` (WARNING/ERROR)** — *Geometry-enforced from the parsed
  `.drawio` model.* Two boundary containers may **nest** (Account ⊃ Region ⊃
  Availability Zone) but two **sibling** boundaries — neither containing the
  other — must not overlap. Overlapping peer boundaries put shared canvas area
  under two labelled groups at once, so a node in that area is ambiguous about
  which boundary owns it (the primary-VPC box bleeding into the passive-VPC box
  is the canonical defect). WARNING for `flow`; **ERROR for `landscape`**, where
  the nested boundary hierarchy is the primary device that keeps a large
  as-built legible.

- **Label-aware geometry (applies to `container-padding` and `node-overlap`).**
  A node's footprint is not its 78×78 icon box alone — the service name renders
  in a caption band **below** the icon (`verticalLabelPosition=bottom`), and that
  band collides with the next row and the container border exactly as the icon
  does. Both `container-padding` and `node-overlap` therefore measure the
  **footprint** (icon box grown downward by one label line, ~30px = three grid
  steps), not the bare icon. A label that reaches a boundary border or the icon
  of the row below is a finding even when the icons themselves clear each other.

- **`text-padding` (WARNING)** — Every text/legend/note box with a **visible box**
  (a concrete `fillColor=#…` and `strokeColor=#…`) must set uniform inner padding
  on all four sides (`spacingLeft/Right/Top/Bottom`, one grid step = 10px) so no
  line of text abuts the border. A borderless cell — the diagram title or a free
  label that sets no concrete fill+stroke — has no box to pad and is exempt. The
  shared builder's `_TEXT_STYLE` carries this padding, so every generated diagram
  passes; a hand-authored box that drops the tokens trips the rule.

- **`text-contrast` (WARNING) / `line-contrast` (ERROR since 1.18.0)** — *New in 1.15.0; `line-contrast` promoted to ERROR in 1.18.0 (0 findings on the 64 shipped artifacts and the 30 `tests/fixtures` diagrams, so the promotion blocks nothing that ships; there is no per-rule override and `--fail-on` cannot relax an ERROR, since any ERROR makes the artifact ineligible for publication; fix the stroke colour or declare the dark page with `mxGraphModel@background`). Style-enforced from the parsed model (`rule_engine.contrast`).* Contrast is the WCAG 2.x ratio `(L1 + 0.05) / (L2 + 0.05)` of the relative luminances, in [1, 21] and symmetric. `#777777` on white is 4.48:1, so it fails 4.5:1. Backdrop model, deliberately conservative: the page background is `mxGraphModel@background` when concrete, white when absent or `none`, and unknown (cell skipped) when otherwise unresolvable; the base backdrop of a cell is the fill of its nearest ancestor container (by `parent`) with a concrete `fillColor`, else the page background; text drawn outside its shape (`verticalLabelPosition=bottom|top`, `labelPosition=left|right`, which is how every service icon is captioned) is judged on `labelBackgroundColor` or the base backdrop; text inside a shape on its concrete `fillColor` (`fillColor=none` means the base backdrop); an edge label on `labelBackgroundColor` or the base backdrop; an edge stroke on the base backdrop. Known gap: containment is structural (`parent`), not geometric. A cell with no label is not text-judged; only edges are line-judged. A colour that cannot be resolved is skipped, never guessed. Offenders are the cell ids, sorted. The shipped examples produce no finding; the two findings on the SEP network fixture are the AWS public-subnet caption `#248814` on `#F2F6E8` (4.15:1) taken from the draw.io AWS palette (since 1.19.0 the mapping caption and the fixture use `#1D6B0E`, 6.0:1, so those two findings no longer occur).

- **`legend-boundary-coverage` (WARNING)** — *New in 1.10.12 (WS11, C10).
  Geometry-enforced.* The Mandatory Legend Block names the outer/inner boundary
  only when that boundary is actually on the canvas
  (`diagram_layout.legend_lines_for`, 1.10.7). A Legend that still lists `Inner
  boundary = Network Boundary …` on a diagram that draws **no nested (network)
  boundary** — an account-only context diagram — describes something the reader
  cannot find; the mirror holds for `Outer boundary`. This was the C10 defect:
  SEP 01 and 04 draw only the SEP account box but assembled their Legend from
  `STANDARD_LEGEND_LINES`, so both listed an inner boundary. The drawn
  boundaries are read **structurally** from the nesting of the parsed container
  boxes (`geometry.check_legend_boundary_coverage` /
  `geometry._container_nesting`): `has_outer` is "≥ 1 Boundary container
  drawn", `has_inner` is "≥ 1 Boundary container nested strictly inside
  another". So an `account ⊃ vpc` stack passes, a lone account box fails the
  inner line, and a set of sibling region boxes (the HA summaries, which the
  builder already omits both lines for) raises nothing. Provider-neutral — it
  reads geometry, not a mapping. The engine applies `legend_lines_for` on every
  build path (`build_diagram` when `legend_lines is None`; the SEP scripts call
  it explicitly), so generated diagrams never trip it; it is published so a
  hand-authored Legend is held to the same standard. **1.13.0 phase 3 item 17
  (F5):** the check is extended past the outer/inner lines — a Legend line
  that NAMES a **Region**, **Availability Zone** (or ` AZ `) or **Subnet** which
  is not among the drawn container KINDS is flagged too (08's pre-fix
  "Account > Region > VPC" with no Region box on the canvas). This half is
  precision-first: the linter classifies the drawn container kinds from the
  provider mapping with `classify_container_kinds` (the same style-signature
  recognition `container-style` uses) and passes the set as
  `check_legend_boundary_coverage(..., drawn_kinds=)`; only when that
  classification is available is a named-level line judged. A C4 /
  unrecognised-style diagram leaves `drawn_kinds=None`, so only the structural
  outer/inner check runs and nothing new is flagged. Reason
  `legend-names-undrawn-boundary`; offenders = the offending legend line(s).
  Advisory (WARNING) on both classes.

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
  (it cannot know Azure SQL DB is regional while AWS RDS is VPC-scoped), so an S3
  bucket drawn inside a VPC linted clean. They now also fire from the node's
  ROLE when the diagram title names exactly one provider, judged against
  `profiles/service-scope.yaml` — the machine-readable form of the Service Scope
  tables in `provider-profiles.md`:

  | Provider | `network` (must be inside a drawn VPC) | `outside_vpc` (never inside a VPC) |
  | --- | --- | --- |
  | aws | compute_instance, managed_sql, cache, lb | object_store, message_queue, secrets_store, llm_platform |
  | azure | compute_instance, lb | managed_sql, object_store, message_queue, secrets_store, llm_platform |
  | gcp | compute_instance, managed_sql | serverless_fn, object_store, message_queue, secrets_store, llm_platform |
  | oci | compute_instance, managed_sql, lb | object_store, message_queue, secrets_store, llm_platform |

  Precision first: `serverless_fn` on aws / azure / oci (VPC attachment is
  optional), `file_system` (EFS sits correctly in the regional column) and
  `managed_k8s` (a cluster node is a regional control plane plus VPC workers)
  are not listed; `generic` and `kubernetes` have no row; a multi-cloud or unknown title
  is not judged by role; an icon that reverse-maps to several roles with
  disagreeing provider scope is not judged. An explicit `scope=` token still
  wins over the table.

- **`graph-islands` (WARNING)** — *New in 1.10.12 (WS5, C3). Topology-enforced,
  landscape only.* A landscape exists to show how everything relates at once;
  when its connected nodes fall into several components (SEP 09: no edge
  between the SEP account and any of the four external bands) the canvas holds
  several unrelated pictures. Components are computed over nodes with at least
  one edge, minus overlay-marked nodes, so a lone edge-less node stays
  `node-connectivity`'s finding and is not double-reported. offenders = the
  nodes outside the largest component; reason `islands:<n>`. A `flow` is not
  judged (a narrative view may legitimately hold two short paths).

- **`min-font-size` (WARNING)** — Every piece of on-diagram text (node labels, edge
  labels, boundary captions, title cell, and the `Flow`/`Legend` cells) must render at
  **12px or larger**, the accessibility floor from published AWS diagram conventions. A
  diagram whose parsed `fontSize=<n>` tokens include any value below 12 produces a
  WARNING. When no font sizes are parsed (e.g. a programmatic artifact), the rule is
  skipped rather than assumed to pass.

- **`grid-alignment` (WARNING)** — *Geometry-enforced.* Every diagram node's absolute
  x and y origin must be a whole multiple of the model grid step (draw.io `gridSize`,
  default 10) so nodes share one rhythm. A node off the grid produces a WARNING. When no
  geometry is parsed (a programmatic artifact), the rule is skipped.

- **`node-overlap` (WARNING)** — *Geometry-enforced.* No two node icon boxes may overlap.
  **1.13.0 `caption-overlap`:** a node's real footprint is its icon united with
  its caption at the real text width (7.0px/char, `node_caption_box`); two nodes
  whose icon-width footprints clear but whose names print over each other (or
  over the neighbour's icon) — SEP 10's IGW / NAT, 100px apart with 25-char
  captions — are reported under reason `caption-overlap`, offenders both ids.
  Overlapping rectangles (icons drawn on top of each other) produce a WARNING. Boundary
  containers are excluded (nodes are expected to sit inside them).

- **`node-label-length` (WARNING)** — *New in 1.10.0.* A node's label is the
  short display name of a service, not a place for explanatory prose (AWS
  `diagram-as-code`: "do not embed explanatory text into images; use short
  labels; use callouts"). A **service-node** label trips the rule when it
  exceeds **4 whitespace-delimited words** OR **40 characters** — whichever is
  exceeded first. The rule reads the parsed `node_names` only, which the CLI
  populates from **service icon cells**; a Legend, Flow, title, or `callout`
  text cell is structurally excluded from `node_names` (it is a text cell / the
  title cell), so a long legend line or a wordy callout is **never** flagged.
  Explanation that will not fit in a short label belongs in a callout cell keyed
  `overlay=callout` (documented in the Legend, `overlay-legend-coverage`), not
  in the icon label. WARNING on both classes.

- **`ip-range` (WARNING)** — *New in 1.10.0.* An example network diagram should
  use the reserved documentation ranges, never a routable public address that
  could leak or collide with a real network (AWS Networking convention). The
  rule scans the artifact's **on-diagram text** — node labels, edge labels, the
  Legend and the Flow list (which carry callout-style prose) — for an IP
  literal, then classifies each with the stdlib `ipaddress` module. A
  **Public_IP_Literal** — a parseable *global* IP that is neither a
  **Documentation_Range** (IPv4 `192.0.2.0/24`, `198.51.100.0/24`,
  `203.0.113.0/24`; IPv6 `2001:db8::/32`) nor **private** (RFC1918 / RFC6598 /
  RFC6815, loopback, link-local, …) — is a finding. A token that looks
  address-like but does not parse under `ipaddress` is **ignored** (never a
  finding), so prose is not mis-flagged. The rule is **scoped to a
  Network_Diagram** and evaluates nothing else: a diagram is a Network_Diagram
  when its `diagram_class` is `landscape` OR its companion `diagram_type` is one
  of `network` / `infrastructure` / `deployment`; a flow/application diagram
  that incidentally mentions an address is not evaluated. WARNING on both
  classes.
