---
inclusion: always
---

# Diagram Standards

These rules govern every architecture diagram the Diagram Generator produces, across all five provider profiles (`aws`, `azure`, `gcp`, `oci`, `generic`). They are always on: every agent turn inherits them. Given the same inputs, any conforming agent must produce a diagram that passes the lint ruleset in `diagram-lint.md`.

## Source Format: draw.io is canonical (decision D1)

**draw.io (`.drawio`) is the only publishable diagram source.** Every architecture
diagram in the corpus, and every artifact of the mandatory triple, is a `.drawio`
file. A diagram authored in a non-canonical source (`.puml` / `.mmd`) is discovered
by `rule-engine-lint --all` as a diagram Artifact with its `source_format` set and
**blocked with a `source-format` ERROR** — a PlantUML or Mermaid file is not
published as-is, it is converted to a `.drawio` triple before publication.

The matrix below is retained as **source-modelling guidance** for the intermediate
form you may sketch a diagram in *before* rendering it to `.drawio` — it chooses
PlantUML vs Mermaid deterministically from the diagram type and render target. It
does **not** authorise publishing a `.puml`/`.mmd`: whatever the sketch source, the
published artifact is the `.drawio` triple.

| Diagram type | Render target | Modelling source |
| --- | --- | --- |
| C4 / architecture / component / deployment | any | **PlantUML** |
| sequence / flow / state | GitLab Markdown or Backstage TechDocs | Mermaid permitted |
| sequence / flow / state | any other target | **PlantUML** |

Rules:

- The **publishable** diagram source is always `.drawio`. A `.puml` or `.mmd` file
  is a `source-format` ERROR at lint time (`diagram-lint.md`), so convert it to a
  `.drawio` triple rather than shipping it.
- When you do sketch in an intermediate source: a C4, architecture, component, or deployment diagram is modelled in PlantUML, regardless of render target.
- A sequence, flow, or state diagram may be modelled in Mermaid **only** when the render target is GitLab Markdown or Backstage TechDocs.
- A sequence, flow, or state diagram whose render target is neither GitLab Markdown nor Backstage TechDocs is modelled in PlantUML.
- Using Mermaid for any diagram type other than sequence, flow, or state is a lint WARNING (`mermaid-type`).

## Diagram Orientation (axis by diagram type)

Choose the primary layout axis deterministically from the diagram type, so the same system always lays out the same way and matches the convention cloud reviewers expect (`awslabs/diagram-as-code`, AWS reference architectures).

| Diagram type | Primary axis | Convention |
| --- | --- | --- |
| infrastructure / network / deployment | **top → bottom (North–South)** | external/users/internet at the **top** (North), internal resources and administrators at the **bottom** (South); use the horizontal (East–West) direction for redundancy / availability zones |
| flow / application / data-flow / sequence | **left → right (West–East)** | the ordered lanes below read left to right along the primary data flow |
| C4 / component | left → right | container/component boxes read left to right; nest per C4 level |

Rules:

- An **infrastructure, network, or deployment** diagram is laid out **North–South**: the outermost/most-external actor (internet, user, ingress) sits at the top and traffic descends into progressively more internal tiers, with redundant peers (AZ-a / AZ-b) placed side by side on the same row.
- A **flow, application, data-flow, or sequence** diagram is laid out **left → right** following the lane order below.
- The chosen axis is fixed for the whole diagram — do not mix a North–South infra layout with a left→right flow layout in one diagram; split them instead (each still capped at 12 nodes).
- Orientation is **authoring guidance**, not a lint rule: the linter cannot infer a node's external-vs-internal role from geometry alone, so it does not attempt to enforce the axis. Pick the axis from the diagram type above and keep it consistent.

## PlantUML Syntax Constraints

- Every PlantUML diagram uses exactly one `@startuml` and exactly one `@enduml`, and all syntax lives inside that single pair.
- Exclude every preprocessor directive (no `!include`, `!define`, `!ifdef`, `%…`, or any other preprocessor construct).

## Lane Order

Arrange diagram lanes in this fixed order. For a **left → right** (flow/application) diagram the lanes read left to right; for a **North–South** (infrastructure/deployment) diagram the same order reads **top → bottom** (actors/edge at the top, data/on-premises at the bottom). The sequence is identical either way — only the axis changes, per **Diagram Orientation** above:

1. actors
2. edge
3. router
4. asynchronous messaging
5. workers
6. platform core
7. data
8. on-premises

`actors → edge → router → async messaging → workers → platform core → data → on-premises`

(read this sequence left→right for a flow diagram, or top→bottom for a North–South infrastructure diagram).

**Lane semantics (1.10.7).** A lane says *where a node sits relative to the cloud*, not what kind of service it is. **External sources and AWS-/SaaS-operated APIs** (a partner feed, a marketplace catalogue API, Slack, a webhook sender) go in `actors`. **Consumers and notification recipients** (report readers, an e-mail/Slack alert target) **should** sit on the external edge **adjacent to the node that serves them**. When that node is in the last occupied cloud lane (the right-most column of a left→right diagram, the bottom row of a North–South one), that is the far external column, declared in the `on-premises` lane, which the engine draws as that column; the delivery edge is then a short forward run instead of a back-edge across the whole boundary. An account-only spec ranks slots per lane, so a lone consumer lands on the first row; set its `sub` (half a row per step) to put it on its producer's row, so the delivery edge is one straight level run (automatic alignment is open, REVIEW.md G19, target 1.14). Otherwise the consumer shares the `actors` edge with the sources. A **source** API is never put in `on-premises`; apart from that consumer case the lane is reserved for a real data centre or corporate network, and a consumer drawn there gets no On-premise group. (Distilled from the quick-run landscape, 1.10.0, where consumers were spread across `actors` and `on-premises` and the account box grew around them; and from the quick summary, 1.10.7, where a consumer on the source edge forced `Amazon Quick → Quick users` back across the whole account through the `Athena → Quick` spine, while the adjacent placement draws 0/10 crossings at the same outer dead-space 2.43, because the M4 compaction holds external columns outside the account.)

**Slots are contiguous (1.10.7).** Within each lane the `slot` values are **0..k-1 with no gaps**. Never give every node a unique slot across lanes (lane 1 slot 0, lane 2 slot 1, lane 3 slot 2 …): that builds a **staircase** in which each lane starts one column further right, so the canvas grows diagonally and every edge between lanes becomes a long dog-leg. Number slots per lane, from 0, in the order the nodes should read.

**IAM roles and CloudFormation stacks are not data-flow nodes (1.10.7).** An execution role, a service-linked role, or the stack that deployed the workload does not carry data; drawing it as a node adds edges that cross the real flow. Show it as an **attribute** in the node caption or the companion document, as a `callout`, or in a separate `identity` view (see the `diagram_type` taxonomy).

**Automatic flow-aware ordering (1.10.12, on by default).** You no longer hand-number every `slot` to keep the flow reading forward. When a spec leaves a node's position unpinned, the engine orders the **unpinned** slots within each lane/band by a Sugiyama-style neighbour **barycentre** — minimising **back-edges first, crossings second** — so a producer sits left of (above) its consumer without a hand pin. The defaults and the escape hatches:

- **Explicit pins are respected.** A node with `pinned: true`, an explicit `slot`, or a non-zero `sub` nudge keeps exactly the position you gave it; auto-ordering places only the rest around it.
- **`order: manual`** on the spec opts the whole diagram out — the engine draws your declared order verbatim, back-edges and all.
- **`vpc_side: auto`** chooses the VPC-vs-regional column side from edge direction, and the search starts from both sides; **spoke rows** fan around a one-row hub rather than spreading across the canvas; **external peers** are placed adjacent to the producer they serve (the 08 peer band, the 09 Atlas edge). A node may therefore **change lane** when auto-ordering finds a better read — this widens the fixed *Lane Order* above from "exactly as declared" to "declared order unless an unpinned node reads better elsewhere"; pin it (or `order: manual`) to forbid the move.
- **`rule-engine-advise <spec>`** reports, as text or JSON, what auto-ordering changed and which back-edges it removed, so the reorder is auditable. A `manual` spec reports an empty change set.

The guard on the corpus is "no golden gets **more** crossings or back-edges than its WS0 baseline"; where auto-ordering cannot improve a diagram it returns the declared order unchanged.

## Node Limit and Split Rule

- Limit each diagram to a maximum of **12 nodes**. More than 12 nodes is a lint ERROR (`node-count`).
- When a system contains more than 12 nodes, split it into multiple diagrams so that each diagram holds at most 12 nodes, and produce one index document that references every split diagram.
- A cross-cloud composition diagram is also capped at 12 nodes.

## Diagram Class (flow vs landscape)

Every diagram declares a **class** in its companion `.diagram.md` frontmatter
via `diagram_class`, defaulting to `flow`. The class chooses the node-count and
container rules the Linter applies (see `diagram-lint.md` → *Diagram Class*).

- **`flow`** (default) — a narrative / data-flow view answering "how does a
  request move end-to-end?". Keeps the 12-node cap and the numbered-flow-marker
  convention. Use for summaries, request flows, and any diagram a reader follows
  along a single ordered path.
- **`landscape`** — an as-built / inventory view answering "what is actually
  deployed, and how does it all relate at once?". The node cap is relaxed
  (WARNING &gt; 30, ERROR &gt; 50); in exchange, **nested labelled containers are
  mandatory** (Account → Region → VPC → tier), their padding is an **ERROR** not
  a WARNING, and the diagram **must cross-link to a `flow` summary** of the same
  system via `summary_of`.

**The sanctioned pair.** A large system is documented as one `flow` summary
(≤ 12 nodes, the shape) plus one `landscape` as-built (the full inventory),
cross-linked:

- the `landscape` companion frontmatter sets `summary_of: <NN-topic-summary>`;
- the `flow` summary companion frontmatter may set `detailed_view: <NN-topic-landscape>`.

The reviewer reads the summary to get the shape, then drills into the landscape
to reason about specifics. Do **not** split a comprehensive as-built into
several 12-node pages — that destroys the one thing it exists to show (how
everything relates at once). Author it as a single `landscape` instead.

## Choosing the diagram type after inventory (simple / summary / landscape)

After an inventory run, **offer the user a choice of diagram type before
generating** — do not silently pick one. There are three user-facing types; the
first two are the `flow` lint class and the third is the `landscape` class, so
the choice maps onto the two classes above:

| User choice | Lint class | When to offer it | Node budget |
| --- | --- | --- | --- |
| **simple** | `flow` | A single focused view of one workload / request path. The everyday default when the inventory is small or the user wants one clear picture. | ≤ 12 |
| **summary** | `flow` | The ≤12-node *shape* of a large system, paired with a landscape. Sets `detailed_view:` to its landscape; the landscape sets `summary_of:` back. | ≤ 12 |
| **landscape** | `landscape` | The full as-built / inventory view — everything that was enumerated, on one canvas. Required when the inventory is large or the user asks "show everything". Cross-links a `summary` via `summary_of`. | > 12 (WARNING > 30, ERROR > 50) |

Rules:

- **Always present the three options** once inventory is collected, with a short
  recommendation: **simple** for a small account or a single-flow question;
  **summary + landscape** (the sanctioned pair) for a large account, so the
  reader gets both the shape and the full detail.
- **simple** and **summary** are both authored as `diagram_class: flow`; they
  differ only in intent and cross-linking (a `summary` names its `detailed_view`;
  a standalone `simple` names neither). **landscape** is `diagram_class:
  landscape` and MUST cross-link a `flow` summary via `summary_of`
  (`orphan-landscape` ERROR otherwise).
- When the user picks **landscape** for a large system, produce the **pair**: one
  `summary` (≤ 12 nodes, the shape) and one `landscape` (the full as-built),
  cross-linked. Do not split a landscape into several 12-node pages.
- Whichever type is chosen, **every enumerated resource that has a role must
  appear** on the landscape (or on the simple/summary when it is in scope) — see
  *Inventory completeness → diagram* below.

## Topology and comparison classes (`diagram_class: topology | comparison`, 1.20.0, opt-in)

A teaching figure of 13 to 21 nodes has no valid class: `flow` caps at 12 nodes
and `landscape` needs a `summary_of` and makes padding and direction ERRORs. A
companion may declare one of two further classes; every rule not named below
treats them as `flow`, so padding, direction and routing stay WARNING and no
summary is needed. No existing diagram changes.

- **`topology`**: one figure above the flow cap. `node-count` is an ERROR above
  24 nodes.
- **`comparison`**: two or more side-by-side panels (before / after, provider A
  / provider B). A panel is an outermost Boundary container. `panel-node-count`
  (WARNING) holds each panel to 12 nodes and expects two populated panels;
  `node-count` uses the landscape thresholds (WARNING above 30, ERROR above 50)
  for the whole figure. Panels are separate pictures, so `legend-placement` does
  not require the right margin (an overlap is still reported) and `graph-islands`
  stays inert.

## Slide class (`diagram_class: slide`, 1.20.0, opt-in)

A figure that is printed on a presentation slide is read at a different scale
from a page diagram: the same 12 px caption is 6 pt on a slide. A companion may
declare `diagram_class: slide`; every other rule then treats the diagram as
`flow`, and five `slide-*` rules (WARNING) apply. No existing diagram changes.

```yaml
diagram_class: slide
slide:
  figure_width_in: 8.75      # printed width of the figure on the slide
  min_pt: 10                 # smallest on-slide size for captions and labels
  furniture_min_pt: 8        # Flow / Legend (default min_pt - 2)
  aspect: [1.6, 2.3]         # allowed model width / height (default [1.6, 2.4])
  max_model_width: 1600      # px (default 1600, the flow raster budget)
  title: metadata            # metadata | visible (default visible)
```

- On-slide size is `pt = fontSize * figure_width_in * 72 / model_width`
  (`rule_engine.slide.pt_for`; `font_px_for` is its inverse). `slide-min-pt`
  judges it for every labelled cell, `slide-width` and `slide-aspect` judge the
  canvas, `slide-caption-wrap` reports a container caption wider than its box
  at its own font size.
- `title: metadata`: build with `build_diagram(title_mode="metadata")`; the
  title cell is written with `visible="0"`, so a slide that already has a slide
  title does not draw a second one, while `title-versioned` still checks the
  text and `container-style` / `scope-placement` still read the provider from it.
- `build_diagram(flow_xy=(x, y), legend_xy=(x, y))` pin the Flow and Legend
  boxes independently of `legend_x`. On a slide `legend-placement` no longer
  requires the right margin; an overlap with a node or container is still
  reported.
- `build_diagram(approach_step=N)` replaces the 30 px contact approach for the
  builder's route normalisation only (default `None` keeps `STAIR_STEP`); the
  layout engine's routers and the later repair passes keep 30 px.
- The raster gate gives a slide the flow budget: 1600 px wide, 500 KB,
  1000 px high.

## C4 layering & progressive disclosure (guidance)

Do not encode a whole system on one canvas when the reader is asking a broad
question. Follow the **C4 model's progressive disclosure**: start from the widest
view and drill down deliberately, one level at a time. The engine's classes and
types map onto the C4 levels so an author can pick the right level directly:

| C4 level | Engine analogue | Answers |
| --- | --- | --- |
| **Context** | a `simple` `flow` (the widest single view) | who uses the system and what it talks to |
| **Container** | a `summary` `flow` (≈ the shape, ≤ 12 nodes) | the deployable units and how a request moves between them |
| **Component / Deployment** | a `landscape` (the full as-built) | every runtime piece and how it is actually deployed at once |

The principle is **layer, don't overload**: a context/container view carries the
shape; the component/deployment view carries the detail. Reach for a `landscape`
when the question is "what is actually deployed" — not to answer "how does a
request flow", which a `flow` summary answers more clearly.

The layering **mechanism is the existing `summary_of` / `detailed_view` pair**
(see *Diagram Class* and *Choosing the diagram type after inventory* above): the
≤12-node `flow` summary carries the container-level shape and names its
`detailed_view`; the `landscape` carries the component/deployment-level as-built
and names its `summary_of` back. That cross-link is how a reader moves down a
level — read the summary for the shape, then open the linked landscape for the
detail. This item is **guidance only**; the enforced contract remains
`diagram_class` and the `orphan-landscape` cross-link rule.

## Diagram-type taxonomy (`diagram_type`, guidance)

A companion `.diagram.md` MAY declare an optional **`diagram_type`** key naming
the artifact's *intent*. It is **descriptive metadata, not an enforced class** —
the lint-enforced class stays `diagram_class` (`flow` / `landscape`). `diagram_type`
is already read by the tooling (it scopes the `ip-range` rule to a
Network_Diagram: a diagram whose `diagram_class` is `landscape` OR whose
`diagram_type` is `network` / `infrastructure` / `deployment`). The taxonomy is
**provider-neutral by design** — it is the union of the diagram types the three
major clouds' own diagramming guidance names (AWS `awslabs/diagram-as-code`,
**Azure Well-Architected → *Architecture design diagrams***, and Google Cloud's
architecture guidance), reconciled with the **C4 model** levels. Recognised types
and the primary axis each expects (the axis source of truth stays *Diagram
Orientation* above):

| `diagram_type` | Primary axis | Lane reading |
| --- | --- | --- |
| `context` | left → right | actors/edge on the left, the system to the right |
| `block` / `functional` | left → right | **technology-agnostic** capability blocks (an `order queue`, not `Service Bus` / `SQS` / `Pub/Sub`), read left → right along the flow — the pre-`component` abstraction level |
| `container` | left → right | lanes read left → right along the request flow |
| `component` | left → right | container/component boxes read left → right, nested per level |
| `deployment` | **top → bottom (North–South)** | external/internet at the top, internal tiers descending; AZ peers side by side |
| `data-flow` | left → right | ordered lanes follow the data flow (a STRIDE threat-model DFD adds trust boundaries + per-flow protocol/encryption annotations) |
| `sequence` | left → right | participants left → right, time descending |
| `state` | left → right | states read left → right along transitions |
| `network` | **top → bottom (North–South)** | ingress at the top, internal networks descending; redundancy East–West |
| `user-flow` | left → right | steps read left → right along the journey |
| `resilience` | **top → bottom (North–South)** | availability / DR view: redundancy + failover paths, RPO/RTO annotations (East–West peers, North–South failover) |
| `residency` | left → right | compliance data-residency: data location, replication, classification, retention |
| `identity` | left → right | auth/authorization flow: token issuance, trust-boundary changes, on-behalf-of flows |

The last three (`resilience` / `residency` / `identity`) are the **specialized
views** every major cloud's guidance calls out for DR/SLO reviews, regulated
workloads, and security reviews respectively; they are provider-neutral intents,
not new lint classes. The `block` / `functional` level is the **technology-agnostic
capability view** (C4's "component vs container" boundary, Azure WAF's *block
diagram*): name the *capability* (`order queue`) not the *product*, so the same
diagram reads across providers before a `component` diagram binds it to a concrete
service.

A **Network_Diagram may be split into two complementary views** when one axis
cannot carry both concerns: an **East–West** view for redundancy / availability
zones / peer relationships, and a **North–South** view for the ingress-to-internal
traffic descent. Keep each view on a single fixed axis (do not mix North–South and
left→right in one canvas — see *Diagram Orientation*), and cross-link the pair the
same way a summary/landscape pair is linked. This item is **guidance only** — no
lint rule reads `diagram_type` as a class.

## Accuracy over simplicity; retire inaccurate diagrams (guidance)

**Do not sacrifice accuracy for simplicity.** A diagram that is easy to read but
wrong teaches the reader something false, which is worse than a slightly busier
diagram that is correct. The canonical example is a **PaaS service reached through
a private endpoint**: the service is not *in* the subnet, but a simplified drawing
that places it inside the subnet box implies it is. Draw the private endpoint
inside the subnet and the PaaS service outside it, connected by the endpoint — the
accurate shape — rather than collapsing the two for a tidier picture.

**Retire a diagram that no longer answers an active stakeholder question.** A
stale as-built that shows a topology that no longer exists is a liability: readers
trust it and act on wrong information. When a diagram stops matching reality or
stops answering a question anyone is asking, update it or remove it — do not leave
it published for the sake of completeness.

Accuracy is not only a judgement call: it is **enforced for inventory-driven
diagrams** by the *Inventory completeness → diagram* rule above (every enumerated,
role-bearing resource must appear on the landscape; a dropped resource is a
completeness defect caught by `rule-engine-reconcile`). This guidance states the
*principle*; that rule is its enforced companion. This item is otherwise
**guidance only** — no new lint rule.

## Grouping strategies (guidance)

Group resources by **one** consistent strategy per diagram (or per nesting level),
so the reader can tell at a glance why two resources share a box. The four
sanctioned strategies, drawn as Boundary / Network Boundary containers and tied to
the existing *Container Nesting* and *Lane Order* rules:

- **By function (tier).** Group web / app / data tiers together. This is the
  default and it maps directly onto the fixed lane order
  (`actors → edge → router → async messaging → workers → platform core → data →
  on-premises`): a functional group is a contiguous run of lanes.
- **By environment.** Group `dev` / `staging` / `prod` as sibling boundaries. Peer
  environments are **disjoint sibling containers** (never partial overlap), each a
  strict subtree per *Container Nesting*.
- **By availability zone.** Group per-AZ resources into AZ boxes nested inside the
  Network Boundary (Account ⊃ Region/VPC ⊃ Availability Zone ⊃ tier). Redundant AZ
  peers sit **side by side on the same row** (East–West), matching the North–South
  orientation convention.
- **By security boundary.** Group by trust zone — public vs private subnet, a DMZ,
  a security-group perimeter — as nested Boundary containers, so a cross-boundary
  edge visibly crosses the boundary it traverses.

Whichever strategy is chosen, it must respect the nesting tree (a child is fully
inside its parent with padding, siblings are disjoint) and the fixed lane order.
This item is **guidance only** — no new lint rule; the enforced companions are
*Container Nesting*, *Container Padding*, and *Lane Order*.

**Serverless / no-VPC accounts (1.10.7).** An account with no VPC still declares
a **region** container (Account ⊃ Region), so the regional services are placed in
the region column and the account box is not a flat list of icons. Within it,
**functional grouping** — for a data platform, `Ingest` / `Lake` / `Query` / `BI`
/ `Ops` — is the recommended way to keep a dense serverless landscape legible.
This is guidance: `layout()` does not yet nest and size functional group
containers (REVIEW.md D2 / G14, target 1.14). Since 1.12.0 a builder can draw a
captioned group box around a lane run with `DiagramSpec.band_groups`, and since
1.13.0 those boxes are routing obstacles; otherwise express the grouping
through lanes and contiguous slots. **Band row order (1.21.0).** A south band
stacks its groups by `band_row`: a group sits at the lowest `band_row` of its
members and the declaration index only breaks a tie, so reordering the rows
reorders the figure. Which group sits on which row decides most of the routing
quality of a dense band, so `DiagramSpec.band_order="auto"` (or
`layout(band_order="auto")`; default `"declared"`) searches it: every
permutation of the groups (all of them up to `band_order_cap`, 5040 by default,
then a deterministic hill climb) is ranked by the straight-line proxy, the best
`band_order_top_k` (default 2, plus up to two more while none is error-free)
are laid out in full, and the one with the fewest errors, then crossings, wins.
It costs one full layout per candidate (about 40 s each on 27 nodes), so it is
opt-in; `PlacedDiagram.order_report` names the chosen order and the rows to
copy into the spec, and `PlacedDiagram.spec` carries them, so a builder can
freeze the result. Groups must own disjoint `band_row` sets and a group with a
`pinned` member keeps its position. **Column order and notes (1.21.0).**
`DiagramSpec.band_columns` (opt-in, `(group_id, (node_id, ...))` pairs) fixes
the left-to-right order of the listed members of a group within each of its
`band_row`s, the others following by `slot`; `band_order="auto"` never changes
it. A plain `on-premises` row (external nodes in no container) is drawn one pad
below the account when the spec has a south band, instead of inside it. A band-group box
encloses each member caption at its real width, and `build_diagram(
node_caption_wrap=N)` wraps a caption wider than its group box. A note that
explains a node or container is a `DiagramSpec.callouts` entry
`CalloutSpec(id, text, anchor)`: no coordinate; `layout` stacks the notes in a
column right of everything drawn (each at its anchor's height) and clears
`Flow` / `Legend` past it, `placed_callouts(placed)` gives the cells for
`build_diagram(callouts=...)`, and the Legend gains the `callout` line. The
column is outside every container and node but is not a solver obstacle.
**Org-level services** (IAM Identity Center, AWS Organizations
and their equivalents) are not account resources: draw them in a separate
**"AWS Organization / management account"** boundary, or keep them in the
account with a marker/`callout` that names their real scope — never silently
outside every boundary.

## Inventory completeness → diagram (draw what was enumerated)

When a diagram is generated **from an inventory snapshot**, it MUST represent
every enumerated resource that resolves to a diagram role
(`mappings/roles.yaml` — the nine neutral types plus the presentation roles
`cdn`, `dns`, `waf`, `lb`, `cache`, `compute_instance`, `file_system`).

- On a **landscape** (the as-built), coverage is **total**: every enumerated,
  role-resolvable resource is a node. Omitting one is a completeness defect — the
  EFS filesystem that existed in `eu-central-1` but was left off the diagram is
  the canonical failure this rule prevents.
- On a **simple** / **summary** (`flow`, ≤ 12 nodes), coverage is **scoped**: the
  diagram shows the workload or flow in question, so it need not carry every
  resource — but it MUST NOT silently drop a resource that is part of the flow it
  claims to show. If the in-scope resource set exceeds 12 nodes, that is the
  signal to offer a `landscape` (or split), not to quietly omit resources.
- A resource is **only** legitimately absent when it has no role at all. In that
  case add a role to `roles.yaml` and re-run `rule-engine-build-icon-sets` — do
  **not** drop the resource and do **not** substitute a look-alike icon (see
  *Icon Fidelity — one role per distinct service*). A storage service is a
  concrete example: an `object_store` (bucket) and a `file_system` (EFS / Files /
  Filestore / OCI File Storage) are **distinct** roles with distinct icons; a
  file system is never folded into the bucket node.
- Before publishing an inventory-driven diagram, reconcile the node set against
  the snapshot's per-domain JSON (`storage.json`, `compute.json`, …): every
  role-resolvable resource in the snapshot is either drawn or, for a
  simple/summary, consciously out of scope. An unexplained gap is a defect.

**Drawing a resource is not the same as relating it.** Completeness gets the node
onto the canvas; it does not make the diagram an *architecture*. A node with **no
incident edge** tells the reader nothing about how it participates, and when most
of the nodes float, the picture has become an inventory listing with icons. Every
role-bearing node must therefore be either **connected** — at least one edge, in
or out — or **explicitly marked** with an overlay term that declares why it is
not (in practice `standby`, for a symmetric passive peer whose edges mirror the
active side). This is the `node-connectivity` lint rule (WARNING on both classes).
It is a WARNING rather than an ERROR because "connected enough" is a judgement the
author makes: an edge-less node is always worth a second look, but only the author
knows whether the missing relationship is real or out of scope.

## Overlay Vocabulary (findings / state)

A diagram may carry an **optional** second layer of meaning — findings and
state — encoded **redundantly** as shape *and* color *and* label so it survives
grayscale printing and color-blindness. When any overlay marker is used, every
overlay term must be documented in the Legend (`overlay-legend-coverage`
WARNING). The canonical vocabulary:

| Meaning | Shape | Color | Label token |
| --- | --- | --- | --- |
| Spec requires, not deployed | dashed node outline (ring, 2.5pt) | red `#D64550` | `spec-required-not-deployed` |
| Observability overlay | solid node outline (ring, 2.5pt) | blue `#0062AD` | `observability-overlay` |
| Passive peer, edges omitted | dashed node outline | — (never repaint a pack glyph) | `standby` |
| Ops / observability service, not a data-flow step | dotted node outline | — (never repaint a pack glyph) | `supporting` |
| Tentative / inventory-unbacked (node OR edge) | long-gap dashed outline / dashed edge | — (never repaint a pack glyph) | `unconfirmed` |
| No known caller (upstream not in inventory) | dotted-dashed node outline | — (never repaint a pack glyph) | `no-known-caller` |
| May be absent in a given deployment | short-dashed node outline | — (never repaint a pack glyph) | `optional` |
| Explanatory annotation | text callout box | — | `callout` |
| New in version N | badge on node | — | 🆕 |
| Changed in version N | badge on node | — | 🔄 |

Overlay markers are additive: they annotate existing nodes/edges, never replace
the node's own icon or the standard Legend/Flow blocks.

**Machine-readable form.** A marked cell carries `overlay=<term>` in its style —
the token the linter reads for `overlay-legend-coverage` (is the term documented?)
and for `node-connectivity` (is this node's edge-lessness *declared*?). The token
is not the marker: the three human channels (shape, color, label) still apply, so
the marker survives grayscale printing and colour-vision deficiency.

**The shape channel is a ring cell (1.13.0).** `dashed=1` on an `image;` cell has no stroke to dash, and an aws4 `resourceIcon`'s `strokeColor` is the glyph colour, which *Icon Fidelity* forbids recolouring. So `build_diagram` draws the outline as a separate cell, `overlayring-<node id>`, around every node carrying a shaped overlay term (`standby`, `supporting`, `unconfirmed`, `no-known-caller`, and since 1.14.0 `spec-required-not-deployed` and `observability-overlay`, whose rings carry the vocabulary colour at 2.5pt): a borderless rounded rectangle (`fillColor=none`, neutral `strokeColor=#545B64`, `strokeWidth=1.5`, the term's dash pattern), 4px larger than the icon on every side and parented to the node's own host. The node keeps its `overlay=<term>` token (what lint reads) and its own fill. Every parser skips the ring by its id prefix (`constants.OVERLAY_RING_PREFIX`): it is never a node, a Boundary container, a service vertex for `rule-engine-verify-icon`, or a drawn role for `rule-engine-reconcile`. A `standby` node's label also gets its `-standby` suffix from the builder when the author left it off. The suffix is **not doubled** (1.13.0 phase 3 item 16): a label that already names the standby channel — the hyphenated `RDS-standby`, or the word spelled out as the last token (`RDS standby`, case-insensitive) — is left unchanged, so an author who wrote `RDS standby` keeps it rather than getting `RDS standby-standby`; a label whose last word is not `standby` (`Aurora standby replica`) is still suffixed.

**`standby` (v1.6.0).** An active-passive architecture draws every passive peer,
but drawing its full edge set duplicates the active region's topology and doubles
the ink for no new information. A peer marked `standby` states "mirrors the active
one; edges omitted for clarity", which is the sanctioned alternative to real edges
under `node-connectivity`. Its three channels are a **dashed node outline**, a
**`-standby` label suffix** (kept inside the `node-quote` safe set
`[A-Za-z0-9_-]`, so no label needs quoting; `build_diagram` appends it when missing, 1.13.0), and a **Legend entry**. It
deliberately declares **no colour**: *Icon Fidelity* forbids recolouring a pack
glyph, so the marker is additive only. Use it for a genuine symmetric mirror — a
passive region, a standby AZ — never to excuse a node the author simply forgot to
connect.

**`supporting` (1.10.12).** A monitoring, CI-state or configuration service that
supports the workload but is not a step of its data flow (CloudWatch, a
Terraform state-lock table, a parameter store) is drawn and marked
`overlay=supporting`: a **dotted node outline** (`dashed=1;dashPattern=1 3`,
distinct from the dashed `standby` ring) plus a **Legend entry**
(`diagram_layout.overlay_legend_lines` emits the standard one). It is the
sanctioned `node-connectivity` exemption for such a node and is left out of
`graph-islands`; it replaces the anti-pattern of fabricating an edge chain
(SQS → CloudWatch → DynamoDB → SSM) only to keep every node connected. Like
`standby`, it never recolours the glyph.

**A `supporting` node carries no data edge (1.13.0 phase 3).** An edge into or out of a `supporting` node with a numbered marker or any other non-empty label (other than `peering` / `callout`) is a data edge; `supporting-data-edges` reports it, an **ERROR on a landscape** and a WARNING on a flow. Draw the relationship as a callout, or drop the overlay when the node is a real step.

**`unconfirmed` on an EDGE (1.13.0 phase 3 item 18).** `unconfirmed` is also an **edge** marker, not only a node one: an edge the author drew from reasoning rather than from an inventoried fact — an assumed SQS consumer, an inferred downstream call (the 11 SQS consumer, the 09 e21 assumption) — is marked `unconfirmed=True` (`diagram_layout.Edge`), which renders a **dashed line** carrying the `overlay=unconfirmed` style token and a long-gap dash pattern. The meaning is double-encoded as the dashed line + the overlay token + the standard `unconfirmed` Legend line (`overlay_legend_lines` scans edges too). The numeric **marker value is left unchanged** — the `[?]` is not written into the label — so the flow-marker hygiene and `flow-legend` checks that read `label.strip().isdigit()` still see a plain numeric marker; the uncertainty rides the dashed line and the Legend, not the number. Use it to tell an inventory-unbacked relationship apart from an inventoried one on an as-built.

**`optional` (1.21.0).** A node that may be absent in a given deployment (a cache, a feature-flagged service) is marked `overlay=optional`: a short-dashed ring (`dashPattern=3 5`), distinct from `unconfirmed` (which means *not verified*, not *optional*), plus the standard Legend line `optional = may be absent in a given deployment (short-dashed outline)`. Like every overlay-marked node it is exempt from `node-connectivity` and `graph-islands`; an optional node that has edges is still drawn with them. It never recolours the glyph.

**`no-known-caller` (1.13.0 phase 3 item 18).** A truthfully disconnected cluster whose upstream caller is simply not in the inventory (the 03 strapi-alb / ECS / RDS cluster) is marked `overlay=no-known-caller` on its entry node: a **dotted-dashed node outline** plus the standard Legend line. Like `standby` / `supporting`, any overlay-marked node is excluded from `graph-islands` and accepted by `node-connectivity` (`geo.overlay_nodes`), so this term is the sanctioned declaration of why a cluster has no inbound edge — the honest alternative to fabricating one, or to mislabelling a real flow `supporting`. It never recolours the glyph.

**CRITICAL: standby overlay MUST NOT change the icon's fillColor.** The `standby`
marker is applied by adding `dashed=1;dashPattern=6 4;` to the node's style, drawing
the `overlayring-<id>` ring cell (1.13.0) and appending `-standby` to the label. The icon's original `fillColor` (e.g.
`fillColor=#E7157B` for SQS, `fillColor=#ED7100` for Lambda) **MUST remain
unchanged**. A standby node renders the same brand color as an active node — only
the dashed outline and label suffix distinguish it. Changing the fillColor to red
or any other color violates Icon Fidelity and confuses the reader (red means
"blocked/error", not "standby"). If you see a standby node with a changed
fillColor, that is a defect to fix.

**Emphasis vocabulary (1.20.0, opt-in).** A figure may mute or highlight part of itself (a course figure that dims what a scenario does not use; a DR diagram that dims what is not running until recovery). Two terms, set with `Node.emphasis` / `Boundary.emphasis` and written as `emphasis=<term>`:

| Term | Meaning | Rendering |
| --- | --- | --- |
| `muted` | dimmed, not active in this scenario | `opacity=35` on the node or container; the glyph is never recoloured, so Icon Fidelity holds (opacity is not a recolour) |
| `highlight` | emphasised | a solid 3pt neutral ring around a node (`overlayring-<id>`); `strokeWidth=3` on a container |

`standby` + `muted` is the neutral dimmed standby state: the dashed ring says "passive peer", the 35% glyph says "not running", and neither uses the red of `spec-required-not-deployed` (a finding). The Legend must explain every term used (`emphasis-legend-coverage`, WARNING); `build_diagram(emphasis_labels={"muted": "Not running until recovery"})` writes `emphasislabel=<text>` and `emphasis_legend_lines()` builds the Legend line, exactly like the 1.19.0 overlay labels below. A neutral lane or panel is drawn as a dashed box carrying `kind=lane` or `kind=panel`: a container for nesting, never matched to a provider container, so `container-style` does not judge its colours.

**Display labels for overlay terms (1.19.0, opt-in).** The machine token (`overlay=<term>`) stays the key in styles, SARIF and lint output, but a student-facing Legend may name a human label instead. `build_diagram(overlay_labels={"spec-required-not-deployed": "Not deployed until recovery"})` (or `Node.overlay_label` for one node) writes `overlaylabel=<label>` next to `overlay=<term>`; `overlay_legend_lines(nodes, edges, overlay_labels=...)` builds the standard line with the label in place of the token. A label is at least 4 characters and holds none of `; = " ' < > &` or a newline (`ValueError` otherwise). `overlay-legend-coverage` and `overlay-rendered` accept the label when it equals a whole Legend segment (split on `=` and `:`, cut at `(`, `;`, `,`), never a substring of prose. With no label set the standard wording and every output byte are unchanged.

**`callout` (v1.10.0).** A **node label stays short — the service name** — so the
diagram stays localizable and accessible; the provider guidance (AWS
`diagram-as-code`) is explicit: "do not embed explanatory text into images; use
short labels; use callouts". Explanation that will not fit in a short label goes
in a **callout**: a text annotation box carrying `overlay=callout`. A callout is
a **text cell, not a node** — it is not counted toward the node budget and its
own text is never subject to the node-label cap — and, like every overlay term,
it is documented in the Legend when used (`overlay-legend-coverage`). The
enforcement side is the **`node-label-length`** lint rule (WARNING, both classes):
a service-node label exceeding **4 words** or **40 characters** is flagged, which
is the signal to move the prose into a callout. Legend, Flow, title, and callout
cells are not node labels and are exempt.

## Node Quoting Rule

- **draw.io labels are exempt.** In a draw.io cell the `value` is the node's *display label* — free text rendered on the canvas — not an identifier. Write it naturally (`IAM user sep`, not `IAM-user-sep`); do **not** add double quotes, which would render on the canvas. `node-quote` does not flag a draw.io label.
- **PlantUML / Mermaid only:** enclose a node *identifier* in double quotes whenever it contains a space character or any character outside the set of ASCII letters, ASCII digits, hyphen (`-`), and underscore (`_`). Allowed unquoted set: `[A-Za-z0-9_-]`. A special-character identifier that is not quoted is a lint ERROR (`node-quote`). (Since draw.io is the only publishable source per D1, this bites only an intermediate `.puml`/`.mmd` sketch.)

## Mandatory Edge Labels

- Attach a non-empty, descriptive text label to **every** edge.
- An edge with no non-empty label is a lint WARNING (`edge-label`).
- **Numbered flow markers**: prefer a short **numeric marker** (`1`, `2`, `3`, …) as the on-edge label instead of a long prose sentence. The prose description of each step is moved to a dedicated **numbered Flow legend** placed to the right of the diagram (see "Numbered Flow Legend" below). This keeps edges readable and avoids labels overlapping nodes. A numeric marker `N` is a valid, non-empty edge label and satisfies `edge-label`.
- Numeric markers on edges within one diagram are unique and ordered along the primary data flow, starting at `1`.

## Numbered Flow Legend

When a diagram uses numbered flow markers, it includes a **Flow** legend cell placed to the **right** of the diagram body (adjacent to, and separate from, the standard Legend block). The Flow legend:

- Has a value whose first line is exactly `Flow`.
- Lists one line per marker in the form `N. <description of the step>`, in ascending numeric order, covering every numeric marker used on an edge.
- Is a text cell (`style` contains `text;`), so the Linter does not count it as a node.

A numeric marker must not render on a node caption: when an edge's label anchor falls inside a service name, the number overprints it — slide the marker along its edge (`label_pos`) clear of every caption (`marker-label-collision`, WARNING). Nor may a marker render on another edge's line: when a different edge's segment passes within one grid step of the anchor, that line strikes the number. `build_diagram` slides such a marker along its own edge to a clear spot; anything left over is `marker-collision` `marker-on-edge-<id>` (WARNING). A marker must likewise stay off a **Boundary container caption** (the account / VPC / subnet name): a marker whose anchor lands in a container's left-aligned caption text box is `marker-on-container-caption` (WARNING; ERROR on a network / component / flow diagram, 1.13.0 phase 3 item 16), the caption sibling of `marker-on-container-border`. `resolve_marker_collisions` slides it off (phase 4) and never slides another marker onto a container caption.

The standard Legend block additionally documents the marker convention with the line `Numbered markers (1..N) = ordered data flow steps; see Flow list`.

**The marker position is written in the file (1.13.0).** draw.io draws an edge label whose `mxGeometry` has no `x` at the route **midpoint**, and a label at signed `x` at arc fraction `(x + 1) / 2`; lint (`geometry.marker_anchor`) reads it the same way. A long route's midpoint can land far from both ends, so `build_diagram` writes the near-source position of every unpinned numeric marker on a route longer than `geometry.LONG_EDGE_MARKER_LEN` into its `mxGeometry x` (`orthogonalise.pin_long_marker_anchors_text`, value `geometry.near_source_label_pos`) before the marker de-collision pass. The position lint judges is therefore always the position the file renders. A hand-written edge with no `x` is judged at its midpoint.

**`flow_steps='document'` (1.13.0).** The steps live in the companion, but the canvas never loses the Flow: the Flow slot holds an **index** cell (`flow-legend`) with the line `Flow`, any section header lines (Theme 28), and the pointer `Steps 1–N: see companion <name>.diagram.md → ## Flow`; the Legend's marker line becomes `Numbered markers (1..N) = ordered data flow steps; see companion Flow section`. The builder writes the steps into its companion with `diagram_layout.flow_companion_section(flow_lines)`, a `## Flow` section of `N. <step>` lines. The linter reads that section (until the next heading), or a sibling `<name>.flow.md`, whenever the Flow cell carries the `see companion` pointer or the diagram has no Flow cell; numbered markers whose steps are written nowhere are a `flow-legend` ERROR (`flow-steps-missing`).

**Flow and Legend share one width. No-wrap is the default; a narrow pin is the sanctioned exception.** The two right-margin cells (`Flow` and `Legend`) always use the **same width**, so the pair reads as one aligned block with a consistent left/right silhouette (widths equal; heights may differ per content). The width is chosen one of two ways, and only these two:

- **Default — size to content, no wrapping.** The shared width is the **longest line across both** boxes, so every line fits on one line. `build_diagram` computes this automatically when no width is pinned: one `box_w` from the longest Flow/Legend line, applied to both, with each height sized from its own line count plus the uniform inner padding.
- **Exception — pin narrower and let it wrap taller.** When the no-wrap width would push the block past the page or back into the diagram body (a wide as-built, where the longest legend line is wider than the right margin can hold), pin a narrower `legend_w`. The text then **wraps and the box grows taller**, which is correct: a narrow-and-tall Flow/Legend never collides with a node or a container border, whereas a wide one does. `build_diagram`'s height calculation is wrap-aware, so the pinned box is still sized to its real (wrapped) line count. The four shipped HA landscapes take this path at `legend_w=280`.

So wrapping is **not** a defect in itself — wrapping *at the default width* is, because it means the width was hand-set too small for no reason. Reserve enough right-margin page width for `legend_x + box_w` either way, and never let the Legend box overlap the Flow box above it: `build_diagram` pushes the Legend down to clear the Flow box by one grid step, since a long Flow list (or a pinned narrow width) can grow past a caller's requested `legend_y_legend`.

**Sectioned / paged Flow legend for a very long list (guidance, Theme 28).** A Flow legend of **more than ~12 numbered steps** in one box is past what a reader can follow in a single run — the symptom of collapsing a multi-account / multi-subsystem world onto one canvas (the capstone cluster with the summary/landscape pair, Theme 20/21/23). A 20-plus-line legend block is a readability defect even when every marker is covered. The sanctioned remedies, in preference order:

- **Split the diagram first.** A flow needing 20+ ordered steps is usually two or more flows wearing one costume — prefer splitting into per-subsystem flows (each ≤ 12 nodes, its own short Flow legend) with an index document, exactly as the node-count split rule already requires. This is the real fix; a long legend is a signal the diagram is overloaded.
- **Group the legend into sections.** When the steps genuinely belong to one flow, break the single `Flow` list into **grouped sub-headers** (e.g. `Ingest 1–4`, `Verify 5–9`, `Deliver 10–13`) so the reader navigates by subsystem rather than scanning one undifferentiated column. Each group is still ascending-numeric and collectively covers every marker, so `flow-legend` coverage is unaffected.
- **Index on-canvas, detail in the companion.** For an "everything" landscape where splitting is not an option, keep a **short on-canvas index** (the section headers and their marker ranges) and move the full `N. <description>` list into the companion `.diagram.md`. The canvas stays legible; the exhaustive legend lives where length is not a readability cost.

This is **guidance only** — no new lint rule and no change to `flow-legend` (which still requires every numeric marker to be covered by the Flow cell, or, for an index cell carrying the `see companion` pointer, by the companion's `## Flow` section). Since 1.13.0 the third remedy has a first-class idiom: `flow_steps='document'` (above). A grouped or indexed legend is still one `Flow` text cell whose first line is `Flow`.

## Edge Routing

Route edges so that no edge crosses through a node icon and no two edges overlap where it can be avoided. Use orthogonal routing (`edgeStyle=orthogonalEdgeStyle`) for `.drawio` sources. Fix connection points explicitly with `exitX/exitY` and `entryX/entryY` rather than relying on floating connections.

**Vertical spine vs straight bottom drop (Variant A, implemented 1.10.12).** Up to 1.10.6 three statements in this section pulled in different directions: *a target directly below takes the bottom-centre exit — a straight vertical drop*; *the right side is the default because a bottom/top stub crosses the node's own caption*; and *spine edges route via a side corridor, not down the node column*. The target rule that reconciles them is: **a vertical spine whose SOURCE carries a caption below its icon (`verticalLabelPosition=bottom`, i.e. every service node) routes via the side corridor** — exit right, drop in the gap beside the column, enter the target's left/top. **The straight bottom drop is allowed only when no caption is in the way** (a source with no caption under its icon, or a caption placed elsewhere). **The engine now applies this itself (1.10.12, WS2; REVIEW.md D3 / G15, residuals measured in 1.13.0):** `pipeline`/`routers` route a captioned-source spine down the side corridor, and edges are emitted **beneath the vertices** (z-order) so an unavoidable masked case is hidden by the opaque caption background rather than struck across the name. Own-caption cuts are measured by `diagram_layout._own_caption_cuts` (and `scripts/canvas_metrics.py`) and reported by the `edge-crosses-label` rule. After 1.13.0 the 17 shipped goldens carry 5 (one per HA landscape on an overloaded face, one on generic/01) and the SEP regression fixtures carry a few each, mostly on hand-pinned edges or on faces with more than three exits where no side corridor is free (REVIEW.md G15 lists the numbers); the side-corridor guarantee holds only where it is measured. The rule **no longer exempts an edge's own caption** — it reports a bottom drop through the source's own name under the reason `edge-crosses-own-label` (see `diagram-lint.md`). The paragraphs below that still describe a bottom drop to a directly-below target (*A source that fans out downward may leave from TWO faces*, *Fan-out exit ordering*, *Bottom-exit is a last resort*) are kept as the pre-Variant-A reference for the directly-below-with-no-caption case the engine still draws straight; a captioned source takes the side corridor.

**Hand pins and the minimum approach (1.13.0 phase 3).** `build_diagram` gives every route a contact approach of at least `STAIR_STEP` (three grid steps, 30px) before the entry face and after the exit face. A hand-pinned build passes `respect_pins=True`: the finishing passes then never move a pinned edge, and a pin that is already legal (every leg axis-aligned, contact legs head-on, exit right/bottom, entry left/top, no leg back through its own source or into its target from the wrong side; `geometry.pin_is_legal`) keeps its own approach lane, even one shorter than `STAIR_STEP`. An illegal pin is still repaired. The default is `respect_pins=None`: when any input `Edge` carries `points` and `pinned_ids` is not given, those points are treated as legal pins to keep (so a hand-authored, already-legal route is kept verbatim rather than restretched to `STAIR_STEP`). Because an `Edge` cannot otherwise tell a hand pin from a `layout()`/solver route copied into `points`, a generator whose `points` are route SEEDS to normalise (not pins) passes `pinned_ids=()` to opt out — the engine/`layout()`-fed builders and the shipped direct-pin example generators all do this, which is why their goldens are byte-identical. Name real hand pins with `pinned_ids=(…)` so the re-route warning names only real hand pins. A re-routed pin is put back when it alone scores better than the re-route (errors, crossings, overlaps, caption cuts).

**Every leg is explicitly axis-aligned — never leave a corner to draw.io.** An `orthogonalEdgeStyle` edge never draws a diagonal. When two consecutive points of a route are not axis-aligned, draw.io **inserts its own corner and chooses which way it turns** — so an unaligned waypoint is not a diagonal on screen, it is a corner the author did not specify. Its two possible shapes (horizontal-first or vertical-first) can differ by a whole icon: one clears a glyph and the other cuts straight through it. That is how an edge ends up grazing an icon or sliding along a container border while every waypoint in the source looked deliberate, and it is invisible to every other geometry rule, all of which read the points as given.

So the source must fully determine the drawn path. Three concrete requirements, enforced by the `edge-approach` lint rule:

- **Every leg is H or V.** For each consecutive pair in `[exit contact] + waypoints + [entry contact]`, either the x or the y is equal. Insert the corner yourself instead of implying it.
- **The first leg meets the exit face head-on.** A right/left face is left by a **horizontal** leg, a top/bottom face by a **vertical** one. (A corner contact lies on two faces and accepts either.)
- **The last leg meets the entry face head-on**, arriving from an approach lane one grid step outside the face. A horizontal leg running *along* a node's top border into a top-centre entry is the defect: the arrowhead slides across the glyph's edge rather than dropping into it. Turn one step above the node and drop in.

A fourth, related rule: **collapse an overshoot.** A run that passes the contact and comes back along the same axis (`… → (1290, 410) → entry at (1290, 380)`) is one run to 380, not two. The extra point adds nothing and makes the route read as a stutter.

**Contacts are grid-resolved along the face they sit on.** A fraction such as `exitY=0.25` on a 78px icon resolves to `y0 + 19.5` — half a pixel off the 10-grid every waypoint snaps to — which leaves a permanent kink that reads as a bent arrowhead. Nudge the *fraction* until the absolute contact lands on the grid, but snap **only the along-face coordinate**: for a right face only the y, for a top face only the x. Snapping the face coordinate would pull the contact *inside* the glyph whenever the icon is not grid-commensurate (a 64px icon at `x=540` has its right edge at 604; rounding to 600 moves the contact off its own face and silently breaks the directional contract).

Generated diagrams get all of this for free — the layout engine re-aligns every route after each repair pass, and the shared builder aligns at render time — so these rules bite on hand-authored sources and on edges dragged in the draw.io GUI. `scripts/orthogonalise_drawio.py` applies the same rewrite to a `.drawio` in place. (Distilled from a reviewer's hand-edit of the AWS landscape, 2026-09-26: three edges, all three instances of this one defect.)

**Return flows ride the return bus (1.10.12).** A leftward / response edge (a
reply queue, a signed callback, the response to an external actor on the left)
must not rake back across the forward flow between content rows. The engine
offers it a **return bus**: a lane OUTSIDE every content row the run spans
(above the topmost icon or below the lowest caption in its x-span, inside the
innermost container holding both ends), reached by a rise in the gap right of
the source and left by a top drop or a lane in the gap left of the target.
Contract-legal by construction (right exit, left/top entry), it is taken only
when it removes crossings without adding a finding: as `return-bus-*` variants
in the scored search (judged like a face swap) and as bus shapes in the final
crossing-repair pass. A **lower-row reply** is eligible too (1.13.0): a response
whose target sits a full row BELOW the source and not to its right (not only a
same-row leftward one) is offered the bus, since its ordinary row-gap loop cuts
the forward flow between rows (SEP 05 `e7`'s five crossings). It is still taken
only on strictly fewer crossings, so a below-row reply that is already clean
keeps its route. Two replies leaving one node **nest** instead of
crossing: the run that reaches farther left (on a tie, the one whose target
sits farther from the bus, since it detours past the nearer one) takes the
outer lane, the outer rise column and the exit band on the far side of the
inner rise. The engine fixes that nesting by rank before routing, so it does
not depend on the order the edges are routed in. For the Theme 11 callback to an external actor
on the left this replaces the left-face exit. Draw every reply step; do not
fold it into the Flow legend (`flow-step-undrawn`). A step that is genuinely
context-only says `(not drawn)` in its Flow line.

**No double-headed arrows (draw a two-way relationship as two edges).** An edge carries a **single** arrowhead showing the direction of the flow. A two-way relationship is drawn as **two single-ended edges** (preferred — one per direction, each with its own label), or as one edge annotated with the request/response it represents; it is **never** a single double-headed arrow. A double head (a non-`none` `startArrow` *and* a non-`none` `endArrow`) hides which side depends on which and reads as an ambiguous dependency (AWS `diagram-as-code`). This is the `edge-bidirectional` lint rule (WARNING, both classes): the common single-head edge — start `none`, end set — is never flagged; only an edge with a head explicitly placed on both ends trips it.

**The directional contract (the one hard rule — stated first).** Every edge with explicit contact points **exits** its source on the **right or bottom** and **enters** its target on the **left or top**. In draw.io unit-square fractions: a valid exit leans right (`exitX >= 0.5`, which admits the right edge and the top-right / bottom-right corners) or sits on the bottom edge (`exitY == 1`); a valid entry leans left (`entryX <= 0.5`) or sits on the top edge (`entryY == 0`). A left-edge exit (`exitX=0`) or a right-edge entry (`entryX=1`) is the defect. This single rule removes most crossings on a dense diagram and is enforced by the `edge-direction` lint rule — WARNING for `flow`, **ERROR for `landscape`**. Exceptions are the documented corner-exit and back-edge patterns below (both still exit right/bottom, enter left/top).

**Crossing-aware contact selection (1.10.12).** The contract leaves an edge up to four legal face pairs (exit right/bottom × entry left/top). Among them, pick the one that **minimises crossings**, not the one a geometric precondition suggests: a back-edge whose target has a free left gap may still enter its **top** when the left face already takes another arrival (SEP 09 `e3`, Route 53 → CloudFront, cut `e1` on the left face; its top entry is legal, shorter and crossing-free). Two edges converging on one target face nest their approach corridors by **source position**: the source farther from its entry row turns nearer the target, so no approach crosses another (SEP 01 `e4`/`e5`). The engine applies this three ways: the scored search offers the other entry face as a variant for back-edges, converging runs and spines; fan-outs converging on one left face are handed their turn columns by source distance; and a final crossing-repair pass on the finished document (after the caption-safe pass) re-routes either edge of a crossing pair, swaps two converging corridors, or re-routes the pair (with one edge sharing an endpoint) together, keeping a move **only** when the crossing count drops and no new finding appears. A bottom exit is offered only from a source with no caption below its icon (Variant A). What one legal swap could still remove is the `edge-crossing-avoidable` lint rule (WARNING). A crossing no legal face swap removes without adding a finding is a placement matter (flow-aware ordering), not a contact choice.

**Boundary-to-boundary edges (1.10.12).** A relationship between two **containers** — VPC peering, a Transit Gateway attachment, cross-account trust — is drawn as an edge **between the two container faces**, not attached to an arbitrary service inside one of them. An edge endpoint may therefore be a **container id**: the router anchors the contact on the container's face under the same directional contract (exit the source container right/bottom, enter the target container left/top), and the geometry/lint treat the container as the endpoint (so `edge-endpoint` and `structural-integrity` resolve the container ids). This replaces the pre-1.10.12 workaround of hanging a peering edge off the nearest RDS/Lambda proxy (SEP 08 `e9`/`e10`), which misstated the architecture — the peering connects the *networks*, not those hosts. Label the edge with the relationship it represents (`VPC peering`, `TGW`), and — when the peer target is only reached over that link — mark it `supporting` in the Legend as the sanctioned boundary-to-boundary idiom. **Detour past a node in between (1.22.0, FB-65).** When the straight or one-corner run between the two container faces would cut a node drawn between them (a regional service beside the source VPC, so the line reads as starting at the enclosing region), `layout()` routes the edge through the margin lanes instead: it leaves the source container's **bottom** face, runs in the margin between that container and the one enclosing it, and enters the target container's **left** face from a lane two grid steps left of it. The detour is used only when the default route crosses a node, the target lies right of the source, both containers have an enclosing container with room for the lanes, and the detour itself crosses no node; otherwise the default route is kept. **Attached to (1.22.0, FB-117).** An association that is not a network hop (a WAF on an ALB, a policy at a gateway) is drawn with `Node.attachments=("WAF",)`: one small `attach-<id>-<i>` tag per entry stacked down the icon's left edge, skipped by every parser like a role badge. Name each tag in the Legend; the engine does not add the line. Empty attachments emit nothing. **Node and container markers (1.22.0, FB-41/57/63).** A step or tier that is a property of a node or a container, with no edge to carry it (the first step of a journey, a numbered permission layer, a lettered note), is drawn with `Node.markers=("1",)` or `Boundary.markers=("A",)`: a dark disc with a white numeral or letter, hanging on the icon's top-left corner or the container's top-right corner (`nodemarker-<id>-<i>` / `boxmarker-<id>-<i>`, decorations every parser skips; several discs stack away from the corner). Texts are at most 4 characters. `NodeSpec.markers` and `ContainerSpec.markers` carry them through `layout()`/`rule-engine-draw`, and `rule-engine-relayout` keeps them. Explain each marker in the Flow list (`1. Start`, `A. Note`) or the Legend (`A = cache tier`); the `node-marker` rule (WARNING) reports an over-long, duplicated or undocumented one, and `flow-step-undrawn` counts a numeric node marker as the drawing of its step. Empty markers emit nothing. Not yet: a marker anchored to an edge label, a span/bracket over several nodes, a marker plus a text label on one edge.

**Peering from a container (1.13.0).** With `DiagramSpec.peering_as_node=True`, a peering whose endpoint is a `vpc` / `peer_account` / `external_cloud` container is materialized like a node-to-node one: the `vpc_peering` node joins the external band (the external node's, else the first member of the external box), or the between-lane when neither side is external; the leg touching the container keeps the container id and is routed from its face. Leg `-a` carries the edge's marker (else the word `peering`), leg `-b` the word `peering`, drawn as plain labels, never badges.

**No floating connections (pin every contact point).** Because the contract is checked from the contact points, every edge must actually **set** them (`exitX/exitY` + `entryX/entryY`) rather than float its connection to draw.io's perimeter router, which picks a side by geometry and drifts. An edge that sets neither an exit nor an entry point is an `edge-float` finding — WARNING for `flow`, **ERROR for `landscape`** (a dense as-built must pin every side).

**One edge per corridor (no merged lines).** Two **unrelated** long edges must never run in the same straight corridor — same horizontal (or vertical) grid line with overlapping extent — because the two lines merge into one and cannot be told apart. Offset each parallel run by ≥ one grid step onto its own corridor via explicit `<mxPoint>` waypoints. Cross-region / cross-AZ long-haul edges each get their **own** dedicated corridor (e.g. a lane above the AZ boxes or in the inter-VPC gap), one lane each. A **shared trunk is exempt**: edges leaving the *same source* (or reaching the *same target*) may share their stub before branching in opposite directions. This is enforced by the `corridor-sharing` lint rule (WARNING).

**No collinear illusion (1.10.12).** The merged-line defect has a near-miss cousin: two **unrelated** parallel legs that sit **under two grid steps apart** read as a single thick line even though they are not exactly collinear (SEP 03 `e2`+`e11` at y≈127; SEP 08 `e4`/`e5`/`e10` at y≈789). The engine's collinear-shift pass (`collinear_repair`, run after the crossing-repair pass) nudges one leg of such a pair onto its own corridor; a residual pair is the `collinear-edges` lint rule (WARNING, both classes). A shared-endpoint trunk junction and a gap a node icon visibly terminates are exempt, exactly as for `corridor-sharing`.

**Route in the nearest FREE corridor and enter the face that corridor meets (adaptive routing).** A tier-skip or cross-region run does not always take "right corridor → enter top." It picks the nearest **free** corridor and enters the target's face that corridor reaches — all faces used stay contract-legal (exit right/bottom, enter left/top):

- **Tier-skip past an intermediate node, same column, LEFT gap free** → drop in the column's **left** corridor and enter the target's **left** face (the load-balancer→lower-AZ-app case). Cleaner than a right corridor that must step back across the column. Taken only when the enclosing container leaves ≥ 1 grid step to the column's left and no icon sits in that gap; otherwise fall back to the right corridor + top entry.
- **Cross-region hop, target has a clear left approach** (row-rightmost, left face free) → route in the **inter-row gap** between the source row and the row below, then enter the target's **left** face — never along an AZ/VPC top caption. A target with a left neighbour is still reached from the **top**.
- **Free-corridor predicate.** Before choosing a side, verify the corridor lane is empty and the target face has a clear approach (≥ 1 grid step to its neighbour / container edge). This makes a hand-tuned route reproducible for any layout rather than hard-coding coordinates. `edge-crosses-container-label` (below) is the regression gate.

**A long run picks its row band by what else is in that band, and its exit band follows.** This is the one rule that subsumes most of the fan-out and long-haul guidance below, and the one that took the landscape to hand-routed quality. Every fan-out, cross-region hop and back-edge runs a long horizontal leg in a **row gap** — above the row or below it — and three decisions have to agree:

- **The band above a container's first row is free by construction.** Nothing is ever placed between a container's caption strip and its topmost icons, whereas the band *below* a row carries the next tier's drops, the nested boundary boxes and their captions. So a fan-out whose source sits in the topmost row of its container runs **above** the row — *unless* an inbound **top-entry approach** column falls inside the run, because that approach has to cross the band to reach its target and the fan-out would cut it. Check the run's own extent (`source_right … target_x − ½ gap`) against the row's approach columns: an approach at the far left of the row does not block a fan-out running off to the right.
- **The exit band must be on the side the lane is on.** An above-going branch leaves from an **upper** band, a **level** run (a straight hop to a same-row neighbour) keeps the **centre**, a below-going branch leaves from a **lower** band. Leave from the wrong side and the stub has to travel back across the face to reach its lane, cutting every sibling on the way — a descending fan-out that left from *above* the level run it then crossed is exactly this defect. A **back-runner** (one that turns and heads left) goes **outermost**, because its turn column is necessarily the nearest lane to the face, so a sibling turning farther out would cross it at the glyph.
- **One band, non-overlapping runs.** Two long runs in one band get distinct lanes, but distinct lanes do not stop them crossing: each turns vertically at its ends, and when their horizontal **extents overlap**, those turn legs cut the sibling's lane whichever lane each got — symmetrically, so no lane ordering fixes it. Overlapping extents therefore go on **opposite sides** of the row. Claim extents per (row, side), fan-out runs first (their side is forced by the container geometry), then give each long-haul run the first side it does not clash with, preferring its natural side. A **top row** has no band above it, so two opposed runs leaving it cannot be separated — that crossing is the layout's, not the router's.

Corollary: the **overflow valve** below now stands down when a face has an above-lane-capable branch. Three right-face exits can be served one per band (above / level / below) instead of spilling the farthest onto the bottom, which is what the valve was approximating while every fan-out was stuck below its row.

**A crowded right face is relieved by the branch that has a straight drop.** When a node fans out sideways along its row **and** has one branch to the tier directly below it, three exits pile onto the right face and the downward one has to turn, run back under the row and cross both siblings. That branch has a clean vertical available, so it takes it: **bottom-centre to top-centre**, no turns, no lane, nothing to cross. Scoped to a genuinely crowded face (three or more right exits) with **exactly one** directly-below branch, so the engine never has to choose between two bottom stubs.

**Overflow valve: spill a crowded fan-out onto the bottom face.** A node's right face holds only so many distinct fan-out lanes before their below-row corridors tangle with each other and with an adjacent target's straight stub (the `app → cache / db / obj` case: three right exits whose corridors crossed). When a source has **more than two** right-going fan-out edges, spill the surplus onto the **bottom** face, farthest target first (largest dx, declared-order tiebreak): the spilled edge drops straight from the source bottom into its **own** below-row corridor and enters the target's left face, so the right face keeps at most two clean exits. Deterministic and scoped to genuinely over-connected right faces (≤ 2 right edges are untouched); both faces stay contract-legal, so `edge-direction` is unaffected. **Superseded in part:** where an above-row lane is available the branches split across the two bands instead (see the band rule above); the valve still applies when every branch is stuck in the below band.

**A left-corridor fan-out branch exits bottom-LEFT, the straight branch bottom-centre.** When a fan-out source sends one branch down the **left** corridor and another straight down the column, the left branch must leave from the **bottom-left** band and the straight branch keep the **bottom-centre** — otherwise the left branch's immediate leftward step crosses the centre branch's drop at the glyph (edge 4 crossing edge 3). Biasing the left-corridor branch to the left band makes the two bottom stubs diverge from the start with no crossing.

**A source that fans out downward may leave from TWO faces (right + bottom).** When a node is the *start* of several downward flows — a load balancer or DNS branching to two app tiers / two AZs — it reads more naturally leaving from **two contract-legal faces** than cramming every branch onto the right and looping the straight-down one. The rule (v1.5.1, generator-applied): for a source with **≥ 2 downward edges**, the branch whose target is **directly below in the same column** exits the **bottom** (a clean vertical drop into the target's top, exactly like the compact summary's `lb → app` chain); the sibling branches keep the **right** face. This needs no change to `edge-direction` — bottom (`exitY==1`) and right (`exitX>=0.5`) are both legal exits — it only widens which allowed face the engine picks for the straight-down branch. It triggers only when exactly one branch is the clean directly-below drop, so a single-edge source or a fan-out with no vertical branch is unchanged. *Engine behaviour (1.10.12, Variant A):* under the Variant A target rule above, a source whose caption sits below its icon takes the side corridor instead; the bottom drop stays only where no caption is in the way (D3, now closed).

**Spine edges route via a side corridor, not down the node column.** A vertical "spine" hop between tiers in the same column (edge → router → app, app → data) should **not** drop straight down through the column even when source and target share an x — a straight in-column vertical visually collides with the icons and their labels stacked in that column. Instead **exit the source's right, drop in the gap corridor one grid column beside the column, and enter the target's left/top.** (Since 1.10.12 the engine applies the Variant A rule: the straight bottom drop is kept only when the source has no caption below its icon; a captioned source — i.e. every service node — takes the side corridor.) For the canonical HA layout that gap sits between the node column and the next (e.g. a load-balancer at column x routes down the corridor at `x + ½·COL_STEP` — the empty lane between the LB column and the cache column — then into the app node). This keeps the spine legible and leaves the node column clear for labels. (Distilled from a reviewer's hand-edit of the AWS landscape, 2026-09-23.)

**Fan-out along a row: turn up into the target in the gap BEFORE it, not right after the source.** When one node fans out to several targets to its right on the same row (e.g. `app → cache`, `app → db`, `app → object-store`, where cache/db/obj sit two-plus columns away past intervening icons), each edge exits the source's right/bottom, runs along its **own** below-row lane, and makes its **vertical up-turn in the inter-column gap immediately to the LEFT of its target** — then enters the target's left face. Do **not** drop all the fan-out verticals right beside the source: that stacks them a few pixels apart so they read as one merged line, and forces every edge to run the full width under the row. Placing the up-turn in the gap just before each target (`target_x − ~½ gap`) instead spreads the verticals across the row (one per target, well separated) and keeps each horizontal run only as long as it must be. Pair this with **distinct below-row lanes** (each edge its own y, ≥ 1 grid step apart) so the horizontals never merge either. Net shape: a set of stepped "exit-right → own lane → up-turn just before the target → enter-left" edges that fan across the row cleanly, rather than a bundle of near-parallel lines hugging the source. (Distilled from the reviewer's `app→db` / `app→obj` routing on the AWS landscape, 2026-09-23.)

**A back-edge runs on the side its TARGET is on, and drops in a FREE column.** Two parts, both about not deciding a long route from local information:

- **Corridor side.** A back-edge (or cross-region hop) whose target sits a full row or more **below** it loops **below** its own row, not above. Choosing the side on canvas room alone sends a downward hop up over the tier above and back down the length of the diagram to reach a target that was two rows beneath it.
- **Drop column.** The natural column to descend in before a **top** entry is the target's own centre — but only when that column is clear. Where the target sits at the bottom of a **stacked column** (load balancer over application tier over API tier, all at one x) that column is full: the drop cuts every icon above the target, and the clockwise detour then leaves it a couple of pixels off their border, which is the second-rail defect this standard forbids. Take the target's own column when clear, else the **centred lane in the gap beside it** (left preferred, then right, each kept ≥ one grid step inside the enclosing container and the target column), then step across in the lane just above the target and drop into its top. Clearance of one grid step from a column of icons is the floor; more is better.

**A back-edge's turn corridor sits one column beyond its SOURCE, not the canvas edge.** When an edge's target is far to the right (or a back-reference to the left), its first turn happens in the gap **one grid column beyond the source**, and it runs across in a reserved lane from there — it does **not** detour to a far/outer column first (that makes the longest, most border-crossing line on the canvas). Example: a `dns → passive-LB` standby edge turns at `dns_x + ~1 column` and crosses in a mid corridor, rather than travelling to the passive region's own column before turning. (Generalises the earlier "turn near the source" lesson to the spine edges.)

**Never leave an edge endpoint detached.** Every edge's `source` and `target` must reference the **node cell id**, never a floating `<mxPoint>` coordinate. A hand-drag in draw.io can detach an arrowhead onto empty canvas (the edge then has no `source=`/`target=`); such an edge renders as a line to nowhere and trips `edge-float`. Re-attach both ends to their node ids. (This is why the generator sets `source`/`target` explicitly and never emits point-only endpoints.)

**Step sideways before turning (stair, not an immediate right-angle at the glyph).** When an edge leaves a service's side and must then turn, take a short step **into the gap corridor first** and only **then** turn — the turn happens one grid column off the node, not glued to the node's border. Concretely, the first waypoint after a right exit sits at the gap-corridor x (e.g. `source_right + gap`), and the vertical drop happens there — never at the source's exact edge x. A right-angle bend flush against the glyph reads as a kink; a short lead-out step then the turn reads as a clean stair. (Distilled from a reviewer hand-edit, 2026-09-23.)

**One turn at a time; no long vertical run parallel to a node column.** Minimise the number of turns an edge makes, and never run a long vertical **alongside a column of icons** (e.g. hugging the boundary's inner margin next to the app/api column) — it reads as a parallel rail and visually merges with the column. A tier-skipping vertical (e.g. LB → app in the second AZ) routes in an **inter-column gap corridor**, drops once, and enters the target's left/top with a single step-in — not a left-margin detour with a full-height vertical beside the nodes.

**A tier-skip must not cross a fan-out; take the one clear corridor.** When a long tier-skipping edge (e.g. `LB → app-AZ2`) would have to cross the source-tier's fan-out lanes (the `app → cache/db/object-store` below-row corridors all sit to the *right* of the app column), route it instead down the **one reserved corridor that crosses none of them** — the gap on the side the fan-out does *not* occupy (here the left gap, `vpc_left..app_left`, centered), and enter the target's near face. Choosing the crossing-free lane beats a "prettier" central drop that cuts every fan-out horizontal. Verify the chosen corridor's x is outside every fan-out segment's x-range before committing it.

**A bottom fan-out exits DOWN first, then steps (stair from the bottom).** In the rare case a bottom exit is used (target directly below, no label between — see *Label-safe exits*), the edge goes **straight down** into its lane first and only then turns sideways — it does not leave from a bottom corner and immediately veer. (Mirror of the side stair: side → step out then turn; bottom → drop then turn.)

**Step out before turning up, too (not only down).** The stair rule is symmetric for upward turns: a cross-tier/cross-region edge that exits a node's right and must then rise into a corridor **steps sideways into the gap first, then turns up** — the vertical up-leg sits one grid column off the node, never glued to the node's right edge. Example: cross-region `db → db'` exits right, steps to `source_right + gap`, then rises into its corridor.

Directional convention (matches the lane order and provider reference diagrams):

- **Exit side priority (in order).** Choose the exit point by the first rule that fits: (1) **right, centred** (`exitX=1, exitY=0.5`) is the default; (2) **right, biased toward the run's direction** — nearer the top for a target above, nearer the bottom for a target below; (3) **straight down the bottom** (`exitY=1`) **only when that is the shortest path** and no label lies between source and target (see *Label-safe exits*); (4) a **second/third** edge repeats this priority, spread across the side by the even-thirds rule below. The right side is the default because a bottom/top stub crosses the node's own caption.
- **Entry side by the incoming line, then centred.** The entry **side** is chosen by where the line arrives, not by a fixed left-before-top order: a line arriving **horizontally** enters the **left** (`entryX=0`), a line descending **vertically** enters the **top** (`entryY=0`). On that side the point is **centred** (`0.5`) by default. Only when a target takes **more than one** entry do the extra entries **shift off centre toward their own incoming line** (by the even-thirds rule) so each stub meets its line without doubling back. Never enter over the target's own label.
- **Distinct same-side exits (straight line keeps the centre).** A node with **one** edge on a side uses that side's **centre** (`0.5`). When several edges share a side, an edge whose target sits **directly opposite** (same row → a straight horizontal; or directly below → a straight vertical) keeps the **centre** because a straight line is the most readable; the *other* edges spread around it. The only hard requirements are that the exits stay **distinct** (any two ≥ ~⅕ of the side apart, so they never merge into one doubled line at the glyph) and that a side carries **at most three** exits (a fourth means the node is over-connected — split or re-lane). This is deliberately looser than a rigid `0.25/0.5/0.75` grid, so `0.5` + a spread pair, or `0.33/0.66`, are all valid. Lint-checked (`exit-thirds`, WARNING — over-connected side, or two exits that merge).
- **Step out one grid step before turning (exit and entry alike).** An exit runs one grid step straight out of its side before its first turn; an entry runs one grid step straight into its side after its last turn. The corner never sits flush against the glyph — it is one step off, in the gap corridor. This is the *stair* shape stated once for both ends.
- **Clean arrow start (exit slightly past the perimeter).** Start the stub a hair beyond the icon border (`exitX=1.02` with `exitPerimeter=0`, or the matching `exitY`) so the arrow does not bite into the source glyph while the head still lands on the target's entry point.
- **Route around obstacles clockwise.** When an edge must detour around an intervening node, a container border, or another line, go around it **clockwise** (obstacle kept on the edge's left). One fixed turn direction makes the detour deterministic — two agents routing the same edge produce the same path — and stops a detour from doubling back into what it just avoided.
- **Any overlap (edge, or a container border) means step off by one grid step.** If a run would coincide with another edge's corridor **or with a boundary/container border**, offset it by at least one grid step onto its own lane via explicit `<mxPoint>` waypoints. A line riding along a box border reads as part of the border; a line riding another line merges into one. Both are the same fix: step off a step.
- **When space is tight, widen — never narrow — the corridor.** If a corridor cannot hold every parallel run at one grid step apart, grow the gap (push nodes or the container out a step) rather than squeezing runs below one step. More padding is always better than a corridor too narrow to separate its lines. This is the tie-breaker whenever spacing and compactness conflict.
- **Lanes are two grid steps apart by default, one when the band is full, and never shared.** Parallel runs read as separate lines at two grid steps; a band trimmed to ~30px by a container caption strip holds only one such lane, so a second run there drops to **one** grid step — still distinct, still grid-aligned. What must never happen is a run falling back to the band's *midpoint*, because a second run falling back the same way lands on the same line, and a shared lane that was never allocated cannot be repaired: bumping one run moves it onto the other. Allocate, then tighten, and only then give up.
- **A long vertical never coincides with a container border.** A run that sits exactly on a box edge reads as part of that edge. This bites where a lane is derived from the same column as a nested boundary — centring a corridor in a VPC's left gap lands it precisely on the AZ box's left edge — and, more subtly, where a **grid-aligned** corridor (a whole grid multiple) is allocated beside a **non-grid-aligned** container edge: a Boundary box wraps a 78px icon plus padding, so its right edge ends at, say, 728, while the corridor snaps to 730 and reads as riding the border 2px away. The `CorridorAllocator` avoids other *edges*, not container borders, so the layout engine applies this as a finishing pass (`nudge_off_container_borders`, in `_finish`, shared by the scored and legacy routing paths): step the leg to the nearest grid line in the gap that clears every border it would otherwise ride, preferring the smallest move so the lane stays as centred as it can be. This is the `edge-on-container-border` lint rule (WARNING).
- **No edge–node crossings.** An edge must not pass through any node it does not connect; route around it (clockwise, per above) with waypoints, or move the node out of the corridor. A line overlapping an unrelated icon is a defect.
- **Route around a container, not through it.** An edge whose two endpoints are both *outside* a Boundary container must not run its route through that container's interior — a fan-out from a VPC-scoped node to a regional service outside the VPC turns in the gap *beside* the VPC, never dipping into its band. An edge that legitimately enters or leaves a container (one endpoint inside it) crosses its border on that node's side, which is correct. This is the `edge-crosses-container` lint rule (WARNING): the stronger companion to `edge-crosses-container-label`, which guards only the top caption strip. The router realises it by turning the vertical leg in the inter-container gap (`_inter_container_gap_x`).
- **Corridors clear the label band (no line through a caption).** A horizontal corridor placed one grid step under an icon still runs through the **service caption** drawn beneath it (the label band, ~one line ≈ 30px below the icon). Every horizontal run therefore starts **below the source row's label band** (a below-row lane insets past `icon_bottom + LABEL_BAND`), and an over-row corridor insets past the **upper** row's label band. This keeps a fan-out or cross-region run off the names of the row it passes. Enforced by the `edge-crosses-label` lint rule (WARNING): a routed polyline that crosses an unrelated node's label band is flagged, so the icon-box geometry rules (which measure the bare icon) do not let a caption-crossing slip through.
- **Bottom-exit is a last resort, only to remove a crossing.** The default is a right exit (a bottom stub crosses the node's own caption). A tier-skip to a target **strictly below in the same column** MAY exit the bottom **only when** doing so removes a crossing the right-exit route would make and introduces none — verified against the geometry oracle, never applied speculatively. (Consistent with the Variant A spine rule at the top of this section, which the engine enforces since 1.10.12, D3 closed.)
- **No edge–label / edge–legend crossings.** Keep every edge clear of the right-side `Flow` and `Legend` cells; reserve the right margin for those blocks and route edges within the diagram body.
- **Shared trunk, opposite branches (fan-out from one node).** When a single source fans out to targets stacked on the same side, route the edges into **one shared trunk** just outside the source (one clear grid column/row beyond its edge), then branch off it in **opposite directions** — up to the upper targets, down to the lower ones. The branches never overlap, ink and corner count stay low, and the picture reads as a clean tree. This is the one place edges may share a stub (the `corridor-sharing` exemption for a common source/target); prefer it over giving every fan-out edge its own long detour corridor.
- **Fan-out exit ordering (spatial logic).** When a node fans out multiple edges, assign exit points by the **spatial direction of each target** to avoid crossings:
  - A target **directly below** (same column) takes the **bottom-centre** exit — a straight vertical drop. *(Engine behaviour since 1.10.12: under the Variant A spine rule at the top of this section the drop is kept only when the source has no caption below its icon; otherwise the branch takes the side corridor — D3 closed.)*
  - A target **to the right** takes a **right-face** exit — the default direction.
  - A target **to the left** (a back-edge) takes the **bottom-left** exit band (e.g. `exitX=0.25;exitY=1`) if the back-edge must loop under, OR preferably the **right-face** exit with a clockwise loop over/under. Never share the exact same exit point as another edge.
  - Order exits left-to-right across the bottom face: **leftward targets get left-band exits**, **downward targets get centre**, **rightward-then-down targets get right-band exits**. This prevents the "cross your own sibling" defect where a leftward loop crosses a rightward run.
  
  Example: Lambda fans out to SQS (below), Secrets (right-below), and RDS (left-below):
  - Edge to SQS: `exitX=0.5;exitY=1` (centre) — straight down
  - Edge to RDS: `exitX=0.25;exitY=1` (left band) — drops then loops left
  - Edge to Secrets: `exitX=0.75;exitY=1` (right band) — drops then goes right
  
  The three stubs diverge immediately from the glyph with no crossing. Lint-checked: `exit-thirds` (WARNING when too close, **ERROR when identical**).

  **Engine behaviour (1.10.4).** The layout engine now assigns **bottom-face** exit bands by this spatial rule rather than by edge-marker order: when a node's bottom face carries both a leftward target and a straight-down target, the straight-down branch keeps the centre and the leftward branch takes the bottom-left band (a same-column target blocked by an intervening node takes the right band, since it must route around the obstacle). Before this, a low-marker back-edge to the left stole the centre and pushed the straight-down branch to the left band, so its stub crossed the back-edge — the OCI GenAI `hub→obj` (straight down, 8) crossing `hub→sql` (back-edge left, 7). Scoped to the left+down mix, so an all-downward or all-rightward face keeps its existing spread.

- **Straighten a top-entry spine's approach (no near-contact zig-zag).** When the corridor-sharing repair bumps a same-column spine's drop lane to separate it from another edge, it can leave the approach stepping to a near-column, dropping a short stub, then stepping the last grid into the target's top — a visible kink before the entry (the OCI `hub→sec` Vault edge). The engine rebuilds such an approach into a single corner — drop in the (repair-separated) corridor to one lane above the target, step across to the target's contact column, then drop straight into its top — keeping the rebuild only when the settled geometry stays oracle-clean. Applied as a finishing pass in `_finish` after the repair loop settles.

A node should not sit directly between two other nodes on a straight horizontal or vertical line that an edge must traverse; stagger nodes across lanes (vary the row) so edges route around icons rather than through them.

### Named routing patterns (apply to both classes)

These patterns are independent of node count and matter most on dense diagrams.
They were distilled from building a 40-node as-built against this standard.

- **Directional back-edge (exit-right / loop / enter-left).** When an edge's
  target is to the **left** of its source (a back-reference, e.g.
  `Bedrock → Aurora` where Aurora sits in an earlier column), it must **exit the
  source's right, travel in a dedicated over/under corridor, and enter the
  target's left** — never exit the same side it enters. Exiting left and
  re-entering left makes the edge cross its own column. Give the back-edge its
  own grid-step corridor above (or below) the node rows so it clears every icon.
  **Bottom exit is acceptable for a back-edge** only when the target is both
  **below AND to the left** — in which case use the **bottom-left band**
  (`exitX≈0.25;exitY=1`) so the stub drops into a leftward corridor without
  crossing siblings that exit centre or right. Lint-checked: `back-edge-exit`
  (WARNING when a leftward target is reached via bottom-centre or right-band exit
  that crosses other downward edges).
- **Converging edges: corridor y priority by entry x proximity.** When multiple edges **from different sources** converge on the same target's top face (top entry), assign horizontal corridor y-coordinates so **the edge with the entry point closest to the target's left edge (smallest entryX) gets the higher corridor (smaller y), and the edge with the entry point closest to the target's right edge (largest entryX) gets the lower corridor (larger y)**. The rule ensures that vertical drops from the horizontal corridor to the entry points do not cross each other.
  
  Example: `cdn → lb_a` (entryX=0.26, left side) and `dns → lb_a` (entryX=0.77, right side):
  - cdn edge: corridor y=220 (higher) → drops to entry x=140
  - dns edge: corridor y=300 (lower) → drops to entry x=180
  
  With cdn's horizontal run above dns's run, their vertical drops are parallel and do not intersect — cdn drops first (at x=140), dns continues past it and drops second (at x=180). If the corridors were reversed (dns higher, cdn lower), the dns vertical drop at x=180 would cross the cdn horizontal run at y=300.
  
  The general principle: **the last vertical leg (drop to target) has priority for the edge that turns first** — order the horizontal corridors so the vertical drops occur left-to-right (or right-to-left) in the same sequence as the entry points across the target's face.
- **Longer clean detour over a short crossing.** When routing an edge either
  short-but-through an unrelated icon, or longer-but-around it, always choose the
  longer path that stays in declared corridors. A fan-out edge from a stacked
  column must leave through a **side corridor** one grid column beyond the stack,
  not straight through the middle icon of the stack. Ink economy never justifies
  a crossing.
- **Corridor before content.** Decide the horizontal/vertical gap corridors
  *before* placing edges; assign each parallel run its own grid-step column/row
  via explicit `<mxPoint>` waypoints. Do not rely on the auto-router to separate
  parallel runs — it merges them.

## Container Padding

A Boundary or Network Boundary container must leave a margin of at least **one grid step on every side** between the container edge and the nodes inside it, and between a nested container (for example a Network Boundary inside a Boundary) and its parent. Do not place a node flush against, or straddling, a container border. Size containers so their children plus this padding fit without the border clipping a node or its label. A node that shares the container's column (or row) but has **slid past its top/bottom border** — drawn just outside the box it lines up with — is the same defect from the other side: size the container to enclose every resource that belongs to it, and place a resource that does *not* belong (a regional service like S3 relative to a VPC) in its own column clear of that container's band, not below it. The `container-padding` rule flags such a spilled node.

**A node's footprint includes its label.** A node cell is a 78×78 icon, but the service name renders in a caption band directly **below** the icon (`verticalLabelPosition=bottom`). That band collides with the next row and the container border exactly as the icon does, so *padding is measured against the footprint (icon + one label line, ~30px), not the bare icon box*. Sizing a container to the icon boxes alone leaves the labels crowding — or overflowing — the border, which reads as "no padding" even though the icons technically fit. The `container-padding` and `node-overlap` lint rules are label-aware for this reason.

**A container's TOP padding reserves its own caption strip (≥ 60px).** A draw.io group draws its caption *inside* its own top edge, so a uniform 30px pad makes the caption band and the top padding the **same** strip: the first content row then begins exactly where the caption ends, and there is **no corridor lane inside the container above its first row**. Any edge descending into the container has to run through the caption — which is what `edge-crosses-container-label` flags, and what four edges on the re-connected HA landscape did (an account-row hop and a CDN origin fetch slicing `vpc-primary us-east-1`). So the top padding is **`CONTAINER_PAD + CONTAINER_LABEL_BAND` (30 + 30)** while the other three sides keep the bare 30: the caption gets its own strip, the 30px below it is real clearance, and every container gains a legal entry corridor. Two consequences follow for a nested stack: the region band is anchored one caption strip *plus* one pad lower than its lane row would put it (so the container cannot grow upward into the tier above — on the HA landscape, into the account edge row's label band), and an inter-band gap that separates two boxed bands grows by the same strip. The shared layout engine applies all of this in `size_containers` and `_band_packing`; a hand-authored container must budget the same 60px at the top.

**A container holds its own caption (1.10.12).** A container is sized from its children, so a single-node box under a long caption spills its text past the border: the `se vpc-05cd5663a70d3a65c (192.168.128.0/20)` caption on a one-node VPC (SEP 03 / 09) ran ~200px past the box and printed over the next column's "API Gateway (5 APIs)" node. Size every container to hold its caption on its widest line — longest line × the 12px caption estimator (7.0px/char) plus the style's `spacingLeft`/`spacingRight`/`spacing` — or **wrap the caption onto two lines** when widening is not possible (the strip to the right is occupied). The engine widens a laid-out container to its caption, inserting the missing width as a column to its right so the node columns stay aligned (`layout.place.fit_container_captions`); the shared builder grows a hand-placed boundary into free space or wraps its caption (`diagram_layout.fit_boundary_captions`). A caption still wider than its box is the `container-caption-overflow` lint rule — a WARNING, raised to **ERROR on both classes** when the overflowing text prints over a node's icon or caption.

**Text-box padding (Flow / Legend / notes).** Every text box that draws a **visible box** (a concrete `fillColor` and `strokeColor`) reserves uniform inner padding on all four sides — `spacingLeft=spacingRight=spacingTop=spacingBottom=10` (one grid step) — so no line of text abuts the stroke, and is sized from its content **plus** that padding (one 12px line ≈ 16px of leading). Use the one project-wide value everywhere so every box breathes identically. The shared builder's `_TEXT_STYLE` carries these tokens and `build_diagram` auto-sizes the box height, so every generated Flow/Legend cell passes; a borderless title or free label (no concrete fill+stroke) has no box to pad and is exempt. Enforced by the `text-padding` lint rule (WARNING).

## Container Nesting (proper nesting, no sibling overlap)

Boundary containers form a **strict tree**: a child is *fully inside* its parent with padding (Account ⊃ Region/VPC ⊃ Availability Zone ⊃ tier). Two containers either nest (one fully contains the other) or are **disjoint siblings** — they must never *partially* overlap. Two overlapping peer boundaries (for example a primary-region VPC box bleeding into the passive-region VPC box) put shared canvas area under two labelled groups at once, so a node in that area is ambiguous about which boundary owns it. A sibling overlap is a `container-overlap` finding (WARNING for `flow`, **ERROR for `landscape`**).

Practically: give each region/VPC its own horizontal band with a clear gap between peers, size each Availability-Zone box to sit fully inside its VPC with ≥ 1 grid step of padding, and never let two AZ boxes (or two VPC boxes) share an x- or y-corridor. **Sibling containers in the same row share a common top edge and height; in the same column, a common left edge and width** — absorb any padding correction by adjusting the non-shared dimension (width for a row, height for a column), so peer boundaries read as one banded row rather than a ragged step.

**One slot pitch per sibling group (1.10.12).** When several sibling bands stack in one column — the external peer-account / integration bands drawn beside or above an account (the 09 cross-cloud right-hand column) — they share not only a left edge but a **single slot pitch**. The pitch is the widest caption-aware slot across the whole group (never narrower than the icon), so a band is `n_slots × pitch + 2 × pad` wide: bands that hold the **same number of slots are identical width**, a band with fewer slots is proportionally narrower, and the slot columns line up vertically across every band. Sizing each band independently from its own caption footprint — the 1.10.11 defect, where two three-node bands came out 618 and 660 because one carried a wider label — leaves ragged widths and misaligned columns. The engine applies the shared pitch (`layout.place.external_band_pitch` / `size_containers`); a mismatch among aligned same-slot-count siblings is the `sibling-size-uniformity` lint rule (WARNING, both classes).

**Balance the horizontal space: centre nodes in their boundary; keep sibling bands one consistent gap apart.** Do not leave a large dead gap between two region/VPC bands while the nodes hug one side of each. Nudge each band's nodes so they sit **centred within their boundary** (even left/right padding), pull sibling bands together so the inter-band gap is **one consistent step** (not a wide void), and size the enclosing parent (Account) to **wrap the bands snugly** with one grid step of padding — no trailing empty margin. All nudges are whole grid multiples so every origin stays on the grid; the right-margin Flow/Legend column then sits just past the tightened parent, not far out in dead space. (Distilled from a reviewer's space-optimisation of the AWS landscape, 2026-09-23.)

**Sibling region bands are equal size, and their nodes sit centred on the grid.** Peer region containers (the primary and passive VPC, and their matching AZ boxes) must be the **same width** — a passive region is not drawn narrower than the active one. Widen both bands toward the shared centre so their outer edges stay put and their widths match. Within each band, the block of service nodes is **centred** in its VPC with equal left/right padding, and every node origin stays on the grid (a whole grid multiple). Centre the block as a whole (all nodes plus their edge waypoints move together) so routing is preserved; do not centre by eye. This keeps the two regions mirror-symmetric and readable. (Reviewer goal 2026-09-23.)

**Reserve the right margin for Flow/Legend, clear of the cloud.** The `Flow` and `Legend` text blocks live in the right margin, their left edge at least one grid step **past the outermost container's right edge and past every node's footprint (icon + caption), including an external consumer drawn right of the account** — never overlapping the account/VPC boxes or a node, and never parked in the left margin under the actor column. Enforced by the `legend-placement` lint rule (WARNING), which reports `left-of-diagram-body` when a block does not clear the outermost container and `overlaps-<container-id>` when it is drawn on top of one; a block drawn over a node's icon or caption is `overlaps-node-<id>`, an **ERROR** on both classes (1.10.7). The layout engine computes this clearance itself (`layout.repair.place_legend_for`, which `layout()` and `rule-engine-draw` use; it sizes each caption from `DiagramSpec.node_labels`, which a hand-built spec must pass — see *Live Agent Generation → Agent discipline*); a hand-authoring agent must apply the same rule. When the diagram is wide, pin the blocks **narrow and let them wrap taller** rather than run wide into (or past) the diagram body — the sanctioned exception described under *Numbered Flow Legend* above; a narrow-and-tall Flow/Legend never collides with a node or a container border.

**Size a parent's envelope from its deepest child's FOOTPRINT, not its top.** A parent container's bottom (and right) must clear its deepest/rightmost child by ≥ 1 grid step measured against that child's **footprint** (icon + label band), and the child container must clear ITS deepest node the same way. Grow the parent's height/width to satisfy this — never shrink a child box until its own node's label touches its border. Concretely: if the lowest node's footprint bottom is `B`, the enclosing AZ box bottom is ≥ `B + 30`, the VPC box bottom is ≥ `AZ_bottom + 30`, and the Account box bottom is ≥ `VPC_bottom + 30`; the page height follows the Account box. A nested box whose bottom coincides with its parent's bottom (flush) is a `container-padding` finding.

**Containers wrap children snugly — no large empty zones.** A container's size is
derived **from its children**, not from an arbitrary canvas size or visual
preference. The formula for each edge:

- **top**: caption strip + `CONTAINER_PAD` (60px total, see above)
- **left/right**: `min(child.left) - CONTAINER_PAD` / `max(child.right) + CONTAINER_PAD`
- **bottom**: `max(child_footprint.bottom) + CONTAINER_PAD`

A container that leaves large empty space below its lowest child (hundreds of
pixels of dead space) is a sizing defect: shrink the container to hug its content.
Conversely, do not shrink so tight that padding falls below the 30px minimum. The
goal is **snug fit**: children breathe (≥30px padding on all sides), but no more.
When the container has no children (an empty placeholder), size it to show its
purpose — typically 2-3 icon widths — rather than spanning the entire canvas.

This rule prevents diagrams where the Account boundary spans 1800px vertically
but all content sits in the top 800px, leaving 1000px of empty space below that
suggests missing content. Calculate container bounds **after** placing all nodes,
not before. The `container-dead-space` lint rule measures it: an **outer** Boundary
(the Account / Subscription / Project box no other container encloses) warns above a
dead-space ratio of **2.5** (`outer-dead-space`), a nested container above 5.0.

## Canvas quality (Theme 25)

Where `container-dead-space` measures slack *inside one container*, the
whole-canvas health of a lint-clean diagram is the `canvas-quality` rule. It asks
two pure-geometry questions and is advisory (WARNING) on both classes:

- **Aspect sanity.** The canvas bounding box must not run a wild aspect — wider or
  taller than **2.6 : 1** trips `aspect-ratio:<w>x<h>=<r>`. The threshold sits just
  above the widest shipped golden (2.45), so a legitimate two-region landscape
  passes and a runaway strip does not.
- **No large hole.** The **largest empty rectangle** on the canvas — computed
  against every obstacle (each node icon + caption, each outer container, each text
  cell) — must cover **25% or less** of the canvas bbox; above that trips
  `empty-rectangle:<w>x<h>=<pct>%`. A hole bigger than that reads to a reviewer as
  missing content.

**Recalibrated in 1.10.12 (WS6).** The pre-1.10.12 metric was a summed-area
`canvas-utilization` test (outer-boundary + uncontained-icon area below 25% of the
bbox). It had both failure modes: it flagged an evenly spread context diagram of
bare icons (low summed area, but no actual hole) and it *passed* a canvas with one
large void (enough summed area elsewhere). The largest-empty-rectangle test
replaces it, so the rule now flags the hole a reader would notice and leaves a
dense-but-spread diagram alone. Every shipped golden is at most 21% largest-empty.

## External actors and on-premises sit OUTSIDE the cloud boundaries

An actor (lane `actors`) or an on-premises / external-datacenter node (lane `on-premises`) is **not** an account/region resource and must be placed **outside** the stack Boundary and Network Boundary containers. Only cloud resources live inside them. On-premises resources get their **own** boundary container (an On-premise group) drawn outside and separate from the cloud Account/Region boundary — never inside it, and never as a bare floating icon. The cross-boundary edge (a cloud tool → an on-prem server) then visibly crosses from the cloud boundary into the on-prem boundary, which is the point.

Which lane an external node takes follows the *Lane semantics* under **Lane Order**: external sources and AWS-/SaaS-operated APIs are `actors`, each consumer or notification recipient sits on the external edge adjacent to the node that serves it (the far external column, declared in `on-premises`, when that node is in the last occupied cloud lane), and apart from that consumer case `on-premises` is reserved for a real data centre. **Sources share one external edge**, and each consumer sits on the edge next to its producer; never scatter sources across several sides of the account, which forces its box to grow around them (the quick-run 1.10.0 defect, outer dead-space 3.71).

## Service Scope Placement (VPC-scoped vs Regional vs Global)

Cloud services operate at different **scopes** — some require a VPC subnet to deploy
(VPC-scoped), others are **regional managed services** accessed via endpoints, and some
are **global**. The diagram MUST reflect this accurately: a regional service drawn
inside a VPC misrepresents the architecture and implies network isolation that does not
exist.

### Placement Rules

| Scope | Definition | Diagram placement |
| --- | --- | --- |
| **VPC-scoped** | Requires a subnet; instances run inside the network | Inside the Network Boundary container |
| **Regional** | Managed service; accessed via regional endpoints or private endpoints | Inside the Boundary (Account/Subscription/Project) but **OUTSIDE** the Network Boundary |
| **Global/Edge** | Service spans regions or is at the network edge | At the top of the diagram (edge lane) or outside all boundaries |

### Common Service Classifications (by provider)

**AWS:**
- **VPC-scoped:** EC2, EKS (workers), RDS, ElastiCache, ALB/NLB
- **Regional:** Lambda¹, S3, SQS, SNS, Secrets Manager, Bedrock, DynamoDB
- **Global/Edge:** CloudFront, Route 53, WAF (when attached to CloudFront)

**Azure:**
- **VNet-scoped:** VMs, AKS (nodes), Application Gateway
- **Regional:** Functions¹, Blob Storage, Service Bus, Key Vault, Azure OpenAI, Azure SQL DB²
- **Global/Edge:** Azure Front Door, Azure CDN, Azure DNS

**GCP:**
- **VPC-scoped:** Compute Engine, GKE (nodes), Cloud SQL (private IP)
- **Regional:** Cloud Functions¹, Vertex AI
- **Global:** Cloud Storage, Pub/Sub, Secret Manager, Cloud CDN, Cloud DNS, Cloud Load Balancing

**OCI:**
- **VCN-scoped:** Compute, OKE (nodes), Autonomous DB (private endpoint), Load Balancer
- **Regional:** Functions¹, Object Storage, Streaming, Vault, OCI Generative AI

¹ Serverless functions (Lambda, Functions, Cloud Functions) are **regional by default**.
When VPC-attached/integrated, represent them with a VPC endpoint icon inside the VPC and
the function itself outside, or note "VPC-attached" in the label.

² Azure SQL DB can use VNet service endpoints or private endpoints. When using private
endpoint, draw the endpoint inside VNet and the service outside.

**No VPC at all (serverless account).** When the account has no Network Boundary,
the Regional rule still applies: declare the **region** container and place the
regional services inside it (Account ⊃ Region), rather than listing them flat in
the account box. **Organization-scoped services** (IAM Identity Center, AWS
Organizations; Entra ID on Azure; OCI IAM Identity Domains at tenancy level) sit
in a separate organization / management-account boundary or carry a
marker/`callout` stating their scope — see *Grouping strategies* and the extended
per-provider Service Scope tables in `provider-profiles.md`.

### Visual Layout

The reference layout for a diagram with mixed scopes:

```
┌──────────────────────────────────────────────────────────────┐
│  [CDN]  [DNS]  [WAF]                  ← Global/Edge (top)    │
├──────────────────────────────────────────────────────────────┤
│ Account / Subscription / Project                             │
│  ┌─────────────────────────┐  ┌────────────────────────────┐ │
│  │ VPC / VNet / VCN        │  │ Regional Services          │ │
│  │                         │  │                            │ │
│  │  [EKS]   [RDS]   [ALB]  │  │  [S3]   [SQS]   [Bedrock]  │ │
│  │  [EC2]   [Cache]        │  │  [Secrets]   [Lambda]      │ │
│  │                         │  │                            │ │
│  └─────────────────────────┘  └────────────────────────────┘ │
└──────────────────────────────────────────────────────────────┘
```

This separation is **architecturally accurate**: a reader immediately sees which
services are network-isolated (inside VPC) and which are accessed via AWS/Azure/GCP
backbone endpoints (outside VPC but inside the account).

### How the layout engine enforces scope (1.10.3)

The engine applies these rules itself; a spec states only a node's role and its
container:

- **Validation.** Once a spec declares a `region` container for a region, a node
  whose role is `regional` or `global` (`layout.base.ROLE_SCOPE`) may not be
  declared inside that region's `vpc` or `az`. `layout()` raises `SpecError`
  naming the node and telling you to declare the region container instead.
- **Regional column.** Nodes declared in a `region` container are placed in a
  column right of the VPC, inside the region box. A node fed from exactly one
  zone row sits on that row in the inner column. A node fed from several rows (an
  object store every zone writes to) sits in the outer column on its topmost
  feed row, so its rising feeds never cut a single-row feed. Unlinked nodes (a
  queue → worker → secrets chain) stack below it as straight drops. Peer regions
  mirror the arrangement of the region with the most edges.
- **One object store per region**, not one per zone: object storage is
  regional, so a per-AZ bucket misstates the architecture.
- **In-region long hops are never `cross-region`.** `layout()` marks each edge
  `same_region` from its endpoints' regions. The geometric classifier routes a
  long in-region hop as a fan-out and keeps `cross-region` for hops between
  regions. An upward hop to the right (a zone feeding a regional node on a higher
  row) is a fan-out too.
- **Below-left back-edges leave the bottom face** (Rule K). They enter the
  target's top when its column is clear, else its left face from a free lane
  beside the column that is off every container border.
- **A VPC service row narrower than its zones is centred over them**, so
  top-entry drops land mid-box instead of under the left-aligned region and VPC
  captions.

### Private Endpoints

When a regional service is accessed via a Private Endpoint (AWS PrivateLink, Azure
Private Endpoint, GCP Private Service Connect), draw:
1. The **endpoint** (interface endpoint, private endpoint resource) **inside** the VPC
2. The **service** (S3, Secrets Manager, etc.) **outside** the VPC in the regional zone
3. An edge labeled "private endpoint" or "PrivateLink" connecting them

This accurately shows that the service itself is regional but traffic flows through a
private network path.

## Layout Geometry (canonical, all providers)

Every generated diagram uses one shared numeric layout so AWS, Azure, GCP, OCI, and generic diagrams read identically. The **AWS golden example** (`examples/aws/01-aws-agent-platform.drawio`) is the reference; the values below are its distilled standard. The shared builder `src/rule_engine/diagram_layout.py` implements them and is the mechanism new diagrams should use — a new provider supplies an *icon renderer*, not new geometry.

| Constant | Value | Meaning |
| --- | --- | --- |
| Icon footprint | **78 × 78** | Every service node's cell is a 78×78 square (`aspect=fixed`). |
| Label placement | `verticalLabelPosition=bottom;verticalAlign=top;align=center;fontSize=12` | The label sits directly under the icon. The node cell equals the icon size so the label hugs the icon — never a taller footprint that pushes the label away. **12px is the minimum** (see Accessibility & Contrast). |
| Column step | **220** | Horizontal distance between adjacent node columns (lanes read left→right). |
| Row step | **160** | Vertical distance between adjacent node rows. |
| Grid step | **10** | Model `gridSize`; every node origin (x, y) is a whole multiple of it. The `grid-alignment` lint rule enforces this. Column step (220) and row step (160) are the reference rhythm; individual rows may differ but stay grid-multiples. |
| Container padding | **≥ 30** | Padding between a container border and its children / a nested container (≥ 1 grid step; the reference uses 30). |
| Legend column | right margin | The `Flow` and `Legend` text cells stack in the right margin, clear of the diagram body. |

**Icon size is uniform.** All service icons render at the same 78×78 footprint regardless of the source asset's native aspect ratio. The exact stencil id / style string for each provider is authoritative in `mappings/<provider>-icons.yaml` — never hand-write or guess a `shape=mxgraph.<lib>.<id>` (an unknown id renders as an empty box → `icon-resolved` ERROR; see `asset-packs.md`). AWS (`mxgraph.aws4.*`) and GCP (`mxgraph.gcp2.*`) resolve to draw.io built-in stencils; Azure and OCI use **custom imported** shape libraries (`icon_source: custom` in their mapping — Azure V24 and the OCI draw.io style guide), not built-in libraries, so their packs must be imported into draw.io before the ids resolve. Whatever the source, the node is one flat cell at 78×78. For OCI the official stencil is embedded, its baked-in caption is **stripped** (so the node carries exactly one label — the service name), and the icon is scaled uniformly into the 78×78 square. Do not let a stencil's own caption double the label or distort the aspect ratio.

**Reference topology (hub-adjacent-to-data).** Place the platform-core hub in the column **immediately left of the data column**, with asynchronous-messaging and worker nodes stacked in the rows **above and below** the hub — never between the hub and the data stores. This keeps hub→data edges short and straight and leaves the data column reachable without crossing an intervening icon.

**North–South reference geometry (infrastructure/deployment diagrams).** The canonical values above describe the default **left→right** flow layout. For a **North–South** infra diagram (see *Diagram Orientation*), rotate the same grid 90°: the eight lanes become **rows top→bottom** (actors/edge at the top, data/on-premises at the bottom), spaced by the **row step (160)**; nodes within a tier are placed **left→right across columns** spaced by the **column step (220)**, with redundant peers (AZ-a / AZ-b) side by side on the same row. Icon footprint (78×78), grid step (10), container padding (≥ 30), and the right-margin Flow/Legend column are unchanged. The geometry-enforced lint rules (grid-alignment, container-padding, node-overlap, edge-routing) apply identically on either axis, since they measure absolute coordinates and are orientation-agnostic. (`examples/aws/03-aws-hybrid-infrastructure.drawio` is the North–South infrastructure golden, REVIEW.md D9.)

**Edge routing on the grid.** Route every edge orthogonally (`edgeStyle=orthogonalEdgeStyle`), start stubs just past the source perimeter (`exitPerimeter=0`), and enter left/top, exit right/bottom. When two or more edges would share a corridor, give each explicit `<mxPoint>` waypoints on its own grid column/row, offset by ≥ 1 grid step, so no two lines overlap and no line crosses an unrelated icon or a legend block. When several nodes stack in one column, route edges among them through a side corridor (one grid column left or right of the stack) rather than straight through the middle icon.

**Layout quality is now lint-enforced.** The linter parses the `.drawio` geometry and checks `grid-alignment` (node origins on the grid), `container-padding` (≥ 1 grid step inside every boundary), `node-overlap` (no icons drawn on top of each other), and `edge-routing` (orthogonal edges; a waypoint-free edge may not run straight through an unrelated node). These are advisory WARNINGs — they surface layout defects without blocking publication.

## Icon Fidelity (one role per distinct service)

A node's icon is only ever as correct as the **role** it is mapped to. A service that is semantically different from an existing role gets its **own role** with a per-provider icon — never a look-alike reused from another role. A CDN is not an object store; a DNS/traffic-manager is not a load balancer; a WAF is not a generic secrets store. The presentation roles beyond the nine neutral resource types (for example `cdn`, `dns`, `waf`, `lb`, `cache`) are declared in `mappings/roles.yaml` and resolved, per provider, into the committed `mappings/icon-index.json` by the init-time icon-set builder (`rule-engine-build-icon-sets`; see `asset-packs.md`). Diagram generators resolve a role→icon through that index rather than hand-writing an SVG path or stencil id.

Provider specifics:

- **AWS / Azure / GCP** resolve to an official pack file (or, for AWS, a built-in `mxgraph.aws4` `resIcon`). **GCP follows Google's own docs taxonomy**: a service with a dedicated 2025 product icon uses it; a service without one uses its **category** icon (product-first, category-fallback). Cloud CDN has no product glyph, so — exactly as `docs.cloud.google.com` does — it uses the **Networking category** icon. This is Google's convention, not a look-alike substitution.
- **OCI** ships no built-in draw.io library: every OCI node renders via an **embedded stencil** (`OciStencilIcon`, slug from the 218 decoded stencils in `assets/vendor/oci-stencils/stencils.json`), the same mechanism as the OCI golden example. The OCI-red labelled-box form is a **last-resort fallback only when the stencil pack is absent**, never the default — a node that renders as an empty box is a defect.
- **Never customise a pack icon** (no forced opaque `fillColor`, no recoloured stroke). Signal state with an overlay (red dashed ring + label, edge color, badge, legend entry), not by repainting the glyph.

**Look-alike glyphs get a role badge (1.14.0).** Some roles have no dedicated glyph in the official pack and share another role's icon (AWS `bedrock_guardrails` and `bedrock_kb` draw the base Bedrock icon in pack 07312026; GCP category icons serve several networking and security roles), and some dedicated glyphs are near-identical at 48px (Bedrock AgentCore). A mapping entry declares `glyph_family` for such near-identical glyphs and a short `badge` (`GR`, `KB`, `CDN`). When two roles of one family share a canvas, `build_diagram` keeps each node's `role` (emitted as a `role=<name>` style token) and draws its badge as a separate `rolebadge-<id>` cell, an opaque white tag in the icon's top-right corner: additive, never a recolour of the glyph. A builder passes `Node(role=…)` (`rule-engine-draw` does) or an explicit `Node(badge=…)`. A family where two roles still draw unbadged is the `indistinguishable-role-glyphs` lint rule (WARNING).

**Visual render check.** A name-only linter cannot see that a well-formed reference rendered as an empty box, so the pre-export checklist includes a visual pass: confirm every icon actually **renders** in the exported PNG, not merely that its id/path is spelled right. `rule-engine-verify-icon` resolves each reference against the committed index to catch a typo before export.

## Accessibility & Contrast

Every diagram must be legible for reviewers and meet baseline accessibility, aligned with published AWS diagram conventions.

- **Minimum font size 12px.** No on-diagram text — node labels, edge labels, boundary captions, title, `Flow`/`Legend` cells — renders below **12px**. The shared builder pins label and text styles at `rule_engine.diagram_layout.MIN_FONT_SIZE` (12). Text below 12px trips the advisory `min-font-size` lint rule.
- **Contrast ratio ≥ 4.5:1.** Text and lines must reach at least a 4.5:1 contrast ratio against the background. On a white background use a dark text/line color (`#000000` or `#16191F`); never light-gray-on-white. Text inside a filled icon may use the fill's appropriate on-color (e.g. white on a saturated brand fill).
- **Defined background.** Use an explicit white (`#FFFFFF`) background for the exported raster — do not leave it transparent unless the publication target requires a dark/light-adaptive image, in which case use a mid-gray (`#767676`) for lines/text that balances against both schemes. The default vs the transparent exception, and how each is enforced, are documented under *Raster Export Dimensions → Raster background mode (`raster_background`)*.
- **Never encode meaning by color alone (double-encode).** Any distinction carried by color (for example the removed/blocked "red" change marker) must also be carried by a second channel — a shape, a text label, or a legend entry — so the diagram survives grayscale printing and color-vision deficiency. The numbered-flow legend and the change-marker glyphs (🆕 / 🔄) already provide this second channel; keep them.
- **Lines and arrows.** Minimum stroke width **1pt** (the shared builder draws edges at 1.5pt via `diagram_layout.EDGE_STROKE_WIDTH`); solid = primary flow, dashed = secondary/asynchronous; use **open** arrowheads (`endArrow=open;endFill=0`) rather than heavy filled heads. The `arrow-style` lint rule enforces this.

## Documentation IP Ranges (network diagrams)

A network diagram that shows addressing must use the **reserved documentation ranges**, never a routable public address that could leak internal detail or collide with a real network (AWS Networking convention). Use one of:

| Family | Documentation range | Source |
| --- | --- | --- |
| IPv4 | `192.0.2.0/24` (TEST-NET-1) | RFC5737 |
| IPv4 | `198.51.100.0/24` (TEST-NET-2) | RFC5737 |
| IPv4 | `203.0.113.0/24` (TEST-NET-3) | RFC5737 |
| IPv6 | `2001:db8::/32` | RFC3849 |

A **private** range (RFC1918 `10/8` · `172.16/12` · `192.168/16`, RFC6598 `100.64/10`, RFC6815 `198.18/15`) is equally acceptable for an internal-addressing example. A **public** literal outside these ranges is a defect: replace it with a documentation-range address before publishing.

- Write every IPv6 address per **RFC5952** — lowercase hex, and the longest run of zero groups compressed with `::` (for example `2001:db8::1`, never `2001:0DB8:0000:0000:0000:0000:0000:0001`).
- This is enforced by the `ip-range` lint rule (WARNING), which scans a Network_Diagram's on-diagram text — node labels, edge labels, the Legend, and the Flow list — for a public IP literal. A **Network_Diagram** is a diagram whose `diagram_class` is `landscape` OR whose companion `diagram_type` is `network` / `infrastructure` / `deployment`; a flow/application diagram that merely mentions an address is not evaluated.

## Raster Alt Text

- Whenever a diagram includes a raster image, provide non-empty alt text describing the raster image content.

## The Mandatory Artifact Triple

For each `.drawio` diagram named `NN-topic.drawio`, always produce the full triple:

- `NN-topic.drawio` — the draw.io source
- `NN-topic.drawio.png` — the exported raster image
- `NN-topic.diagram.md` — the Companion Document

A `.drawio` file with no matching `.diagram.md` Companion Document is a lint ERROR (`companion-doc`).

If any required output file for a diagram cannot be produced, return a generation error that identifies the diagram and the missing output file, and exclude the partial diagram from publication.

## Raster Export Dimensions

The exported `NN-topic.drawio.png` must stay readable and lightweight, aligned with AWS diagram conventions. **The budget is class-aware**: a `flow` diagram fits a documentation column, so its raster is narrow; a `landscape` as-built exists to show a whole system on one canvas, so forcing it into a flow-width raster shrinks thirty-plus nodes until the icons are illegible (the exact defect the audit surfaced). A landscape therefore exports wider — the class cap is 3600px — and readability at that width is held by the container / padding / overlap / direction rules, not by a narrow cap.

**Scale policy (1.10.12, decision 1).** The export scale is `scale = min(1.5, (budget − 2·border) / W)`, where `W` is the finished model width and `budget` the class cap (1600 flow / 3600 landscape). A canvas that already fits its budget is **upscaled by at most 1.5** (crisp on a HiDPI screen, never inflated to fill the budget — the C11 over-upscaling defect, where a 1360px model was blown up toward 3400px); a canvas **over** its budget is **fitted down automatically** — flow and landscape alike — never requiring a `--max-width` flag, down to a 0.5 legibility floor. So landscapes land near 1.5 (SEP 03 ≈ 2040px, 08 ≈ 2440px, 09 ≈ 3010px, all < 3600; the four HA landscapes at W ≈ 3015 are capped by the fit term at ≈ 1.19), and a flow is capped by the 1600px budget (a ~1400px flow exports at ≈ 1.13). The flow budget is unchanged.

| Property | `flow` target | `landscape` target | Rationale |
| --- | --- | --- | --- |
| Max export width | **≤ 1600px** | **≤ 3600px** | flow fits a doc column (a touch wider for a two-region summary); a landscape needs far more |
| File size | **< 500KB** | **< 2MB** | fast page loads; a wide as-built is inherently heavier |
| Resolution | **72–96 DPI** | **72–96 DPI** | crisp on screen without oversizing |
| Background | explicit **white** (`#FFFFFF`) | explicit **white** (`#FFFFFF`) | consistent rendering across viewers (see Accessibility & Contrast) |
| Outside padding | **8px** all sides | **8px** all sides | clean framing per AWS convention |

Rules:

- A `flow` raster stays at **1600px or less** and **under 500KB**. If a flow diagram cannot meet that while staying readable, that is a signal it holds too much — **split it** (each split still capped at 12 nodes with an index document), rather than exporting an oversized raster.
- A `landscape` raster may run up to **3600px** and **under 2MB** — do **not** split a comprehensive as-built to fit the flow width, since that destroys the one thing it exists to show. `rule-engine-export-raster` (packaged; `scripts/export_raster.py` is a thin shim) picks the budget from the diagram's `diagram_class` automatically (flow → 1600px, landscape → 3600px) and sets the scale to `min(1.5, fit)` (above). A landscape is **not** forced to a fixed 3400px width any more; it exports at the model's natural `1.5×` size unless the budget caps it lower.
- The **model** canvas may be larger than the export width (draw.io units); it is the **exported image** that carries the width/size budget. The scale term lands the image within its class budget automatically, fitting an over-budget canvas down rather than demanding a flag.
- **Page size covers the content.** The exported document's `pageWidth`/`pageHeight` always enclose the finished content bounding box (`build_diagram`'s `_cover_page`, 1.10.12 WS1) — containers, text cells, captioned icons and edge points — so a model whose content overran the declared page (SEP 05/09, defect C14) no longer clips on export.
- The class-aware budget **is** enforced — by the raster gate (`rule-engine-check-rasters`), which reads each `.drawio`'s companion `diagram_class` and applies the matching width/size ceiling. (The linter still evaluates only the `.drawio` source and companion, not the PNG; the raster gate is the pixel/byte enforcement point.)

### Raster background mode (`raster_background`)

The exported raster's background is chosen by an optional companion frontmatter key `raster_background`, one of **`white`** (the default when the key is absent) or **`transparent`**. The two exist because the official guidance points two ways for two publication targets, and both are valid:

- **`white` (default).** The AWS icon-styling guide wants an explicit white (`#FFFFFF`) background for a crisp, consistent render across viewers. This is the behaviour every diagram has always had, so every pre-1.10.0 companion — which declares no `raster_background` — keeps the exact opaque-white export and the exact opaque-white gate check, unchanged. Use a dark text/line colour (`#000000` / `#16191F`) on it.
- **`transparent`.** The AWS Networking docs guide wants a transparent, dark/light-adaptive raster so one image reads on both a light and a dark page. When `raster_background: transparent` is set, the exporter renders **without forcing white** (draw.io `--transparent`), producing an alpha-channel PNG, and text and lines use a mid-gray **`#767676`** that balances against both schemes (never black-on-transparent, which vanishes on a dark page, nor white-on-transparent, which vanishes on a light one).

Any value other than `transparent` (a typo, an unexpected token) falls back to `white`, so the safe opaque-white check is never silently dropped.

Enforcement (`rule-engine-check-rasters`, reading the companion `raster_background`):

- `white`/absent — the raster **must** be an opaque white-background PNG: colour type 0/2 (no alpha channel), no `tRNS` chunk, and a white first scanline. Byte-for-byte the pre-1.10.0 check.
- `transparent` — the raster **must** carry an alpha channel (colour type 4 gray+alpha or 6 RGBA) and a **transparent** first pixel, rather than the opaque white a light target wants.

## Title Cell Format

Every diagram title cell encodes exactly:

```
<provider> <workload> — <boundary id> / <region> | <date> | vN

```

where:

- `<date>` is an ISO 8601 calendar date in `YYYY-MM-DD` form.
- `vN` is the letter `v` followed by a positive integer (for example `v1`, `v2`).

**Design-time diagrams (1.21.0).** A diagram of a system that is not deployed yet has no account boundary or region. Its companion declares `design_time: true` (optional frontmatter, `kb-frontmatter.md`), and its title may then be `<provider> <workload> | <date> | vN`; the `— <boundary id> / <region>` part is optional and, when present, the region may contain spaces. Date and version stay required. Without the key the full format above is required, so a live diagram's title is never relaxed. Do not invent placeholder account ids to satisfy the format.

A title cell missing the version identifier or the date is a lint WARNING (`title-versioned`). Express every Change Marker description using an ISO 8601 date (`YYYY-MM-DD`); exclude all relative time expressions (no "yesterday", "last week", etc.).

## Mandatory Legend Block

Every diagram includes a Legend that defines all of the following:

- **solid line** = primary flow
- **dashed line** = asynchronous or event-driven flow
- **red** = blocked or missing or disabled
- **🆕** = new in version N
- **🔄** = changed in version N
- **outer boundary** (captioned, provider container style) = the stack Boundary (Account / Subscription / Project / Tenancy / Environment)
- **inner boundary** (captioned, provider container style) = the Network Boundary (VPC / VNet / VCN / Network). Boundary **stroke color follows the Provider Profile brand palette** (e.g. AWS Account `#CD2264` / VPC `#8C4FFF`, an AWS peer account `peer_account` the grey `#7D8998` account group and an `external_cloud` box a dashed grey rectangle (1.13.0); GCP Project `#4285F4` / VPC `#34A853`; the `generic` profile uses grayscale — `#333333` for the stack boundary and `#666666` for the Network Boundary; the exact style is `containers.*.style` in `mappings/<provider>-icons.yaml`, enforced by `container-style`). Distinguish the two boundaries by their **outer-vs-inner nesting and their captions** (the line style is the provider's: AWS groups are solid, Azure's VNet dotted, OCI's Region filled), never by color alone (see Accessibility & Contrast — double-encode). The legend entry names each boundary in words so it is correct for every provider.

The **outer boundary** and **inner boundary** entries are required only when that boundary is actually drawn (1.10.7): a serverless account with no VPC omits the inner-boundary line, and a diagram that draws only region boxes (the HA summaries) omits both. A legend line for a boundary that is not on the canvas describes something the reader cannot find. The shared builder applies this automatically (`diagram_layout.legend_lines_for`, from each `Boundary.kind`, wired into **every** build path in 1.10.12 WS11); a builder that declares no kinds keeps the full standard legend. **This is now a checked rule (1.10.12, WS11):** a Legend that names an `Outer boundary` with no Boundary container drawn, or an `Inner boundary` with no nested network boundary drawn (the account-only context diagram still listing an inner boundary — SEP 01/04, defect C10), is the `legend-boundary-coverage` lint rule (WARNING). The drawn boundaries are read structurally from the parsed container nesting, so the rule is provider-neutral. It is the mirror of `legend-present`: that one checks the Legend exists, this one checks it does not describe a boundary the reader cannot find.

A diagram with no Legend is a lint ERROR (`legend-present`). Example PlantUML legend:

```plantuml
legend right
  Solid line = primary flow
  Dashed line = asynchronous / event-driven flow
  Red = blocked / missing / disabled
  🆕 = new in version N
  🔄 = changed in version N
  Outer boundary = stack Boundary (captioned; provider style)
  Inner boundary = Network Boundary (captioned; provider style)
endlegend

```

## Multi-cloud Composition

- Where an architecture spans more than one provider, represent each provider using the icon and color conventions of its Provider Profile.
- A cross-cloud diagram is limited to a maximum of 12 nodes.
- Produce a **C4 container diagram** for a cross-cloud composition that names each provider and labels every cross-provider edge with the data flow it represents.
- Render every Boundary and Network Boundary of each provider using the container group style of the corresponding Provider Profile.
- If a referenced Provider Profile declares no container group style for its Boundary or Network Boundary, return a profile-convention error identifying the affected provider and boundary, and exclude the incomplete diagram from publication.

## Live Agent Generation (hand-authored `.drawio`)

When generating a `.drawio` diagram **without** using the layout engine (`layout()` +
`build_diagram()` pipeline), follow these exact formulas and rules to avoid the
defects that occur when values are guessed.

### Agent discipline (1.10.7, applies with or without the engine)

Distilled from the 1.10.0 quick run, where an agent post-edited the engine
output and published a diagram the gates had not cleared:

- **Never mutate geometry after `layout()`.** Do not resize a container frame,
  move nodes, or recompute `legend_x` on a placed diagram. If the frame is
  wrong, fix the **spec** (lanes, slots, containers) or report an engine
  defect. Check `placed.layout_warnings` (and `placed.degraded`): a non-empty
  tuple means the engine laid the spec out with residual findings, which the
  linter will report.
- **Pass `node_labels` whenever you build a `DiagramSpec` yourself** (by hand,
  or through private builder APIs such as `_boundaries_from` / `_edges_from`).
  `layout()` places the right-margin Flow/Legend past every node's caption, and
  it sizes each caption from `DiagramSpec.node_labels`; without them every
  caption counts as icon-wide, so a wide caption on a node right of the account
  can end up under the Flow box (`legend-placement` `overlaps-node-<id>`,
  ERROR). `rule-engine-draw` sets it for you. Pass the same text you give
  `Node(label=…)`:

  ```python
  labels = {"quick": "Amazon Quick", "users": "Quick users"}
  spec = DiagramSpec(..., nodes=nodes, edges=edges, containers=containers,
                     flow_lines=flow, title=title,
                     node_labels=tuple(labels.items()))
  placed = layout(spec)   # placed.legend_x now clears the widest caption
  ```
- **The final step runs every gate, and only zero BLOCKING findings publish.**
  Run `rule-engine-lint --all --fail-on error,critical`,
  `rule-engine-verify-icon --strict`, `rule-engine-check-rasters`,
  `rule-engine-check-snapshot` and `rule-engine-reconcile`. A red raster gate
  is blocking, exactly like a lint ERROR.
- **Lanes and slots follow *Lane Order*.** External sources and AWS-/SaaS-
  operated APIs are `actors`; a consumer or notification recipient sits on the
  external edge adjacent to the node that serves it (the far external column,
  declared in `on-premises`, when that node is in the last occupied cloud lane;
  otherwise the `actors` edge); a source API is never `on-premises`, and apart
  from that consumer case the lane is only for real data centres. Slots are
  contiguous per lane (0..k-1, no gaps) — never a staircase of unique slots
  across lanes.
- **IAM roles and CloudFormation stacks are not data-flow nodes.** Show them as
  a caption/companion attribute, a `callout`, or a separate identity view.

### Flow/Legend Box Sizing (mandatory formulas)

The two right-margin text boxes (`Flow` and `Legend`) must be sized to their actual
content, accounting for text wrap when a narrow width is pinned.

**Width calculation** (both boxes share one width):
```
chars_per_line = (width - 20) / 5.6   # ~5.6px per 12px glyph
# width = max_line_chars * 5.6 + 20, rounded up to grid (10)
```

`5.6` is `text_metrics.FURNITURE_CHAR_W` (1.13.0): it sizes the Flow / Legend
boxes for appearance, tight to their content. It is deliberately NOT the obstacle
estimate: every lint and routing check that asks "does a line or a box hit this
text?" uses `text_metrics.CAPTION_CHAR_W` = `7.0`px/char, a conservative ceiling
that over-estimates so a line never strikes text the estimator thought was
shorter. Changing the furniture value would resize every golden legend.

**Height calculation** (wrap-aware):
```
visual_lines = sum(ceil(len(line) / chars_per_line) for line in lines)
height = visual_lines * 16 + 20       # 16px leading + 20px padding
```

**Position calculation**:
```
legend_x = account_boundary.right + 30   # CONTAINER_PAD gap
legend_y_legend = max(legend_y_hint, flow_y + flow_h + 10)  # clear Flow by 1 grid step
page_w = max(all_containers.right, legend_x + box_w) + 60   # PAGE_MARGIN
```

**Anti-pattern**: hard-coding `height="200"` without calculating the actual wrapped
line count. A 10-line Flow list at `width=180` can need 340px, not 200px.

### Icon Styles (never invent colors)

Every node icon **must** use the official style from `mappings/<provider>-icons.yaml`.
The style includes the correct `fillColor` for the service family.

**AWS service family colors** (non-exhaustive — always consult the mapping):

| Family | fillColor | Example services |
| --- | --- | --- |
| Compute / Lambda | `#ED7100` | Lambda, EC2, ECS |
| Networking / ELB | `#8C4FFF` | ALB, NLB, API Gateway |
| Database | `#527FFF` | RDS, Aurora, DynamoDB |
| Storage | `#7AA116` | S3, EFS |
| Security | `#DD344C` | WAF, IAM, Secrets Manager, KMS |
| Integration / SQS | `#E7157B` | SQS, SNS, EventBridge |
| AI/ML / Bedrock | `#01A88D` | Bedrock, SageMaker |
| Management | `#BC1356` | Systems Manager, CloudWatch |

**Family colours are glyph fills, not text colours (1.21.0).** On white, `#ED7100` is 3.02:1 and `#7AA116` 3.03:1 (`#01A88D` 3.01, `#527FFF` 3.60), below the 4.5:1 text floor. Use them for the icon fill and for box strokes only. Caption text on a group box takes a darker shade of the same hue (for example `#BD5A00` 4.54:1 and `#5F7E11` 4.69:1); `build_diagram` does this itself for `band_group_styles` (`diagram_layout.band_group_cells` darkens `fontColor` to 4.5:1 and keeps the stroke), and `text-contrast` reports any caption that still falls short.

**Anti-pattern**: inventing a gray `fillColor=#F5F5F5` or white `fillColor=#FFFFFF` for
a service icon. Gray/white is **only** for the `spec-required-not-deployed` overlay
state (an explicit finding, documented in the Legend), never for a deployed service.

**Resolution**: use `icon_resolver.resolve_icon(role, provider)` or read the `style`
field directly from `mappings/<provider>-icons.yaml` for the service's role.

### External Actors and Edge Crossings

Nodes in the `actors` lane (Slack, webhooks, users) and `on-premises` lane sit
**outside** the cloud boundary container. Edges from these nodes to services inside
the boundary **correctly cross the boundary border** — this is not a defect.

**Anti-pattern**: placing external actors inside the Account boundary to avoid
edge crossings, or marking the crossing edge as an error.

## Quick Checklist

- [ ] Published diagram source is `.drawio` (a `.puml`/`.mmd` is a `source-format` ERROR — convert it to a `.drawio` triple)
- [ ] Intermediate modelling source (if sketched) matches the PlantUML/Mermaid decision matrix
- [ ] Single `@startuml`/`@enduml` pair, no preprocessor directives (PlantUML)
- [ ] Orientation matches diagram type: North–South (top→bottom) for infra/deployment, left→right for flow/application
- [ ] Lanes ordered actors → edge → router → async messaging → workers → platform core → data → on-premises
- [ ] ≤ 12 nodes (else split + index document)
- [ ] draw.io labels written as natural display text (no literal quotes); node-quote applies to `.puml`/`.mmd` identifiers only
- [ ] Every edge carries a non-empty label (numeric marker `N` counts)
- [ ] Numbered flow markers used; prose moved to a right-side `Flow` legend
- [ ] Orthogonal edge routing; no edge crosses an icon; entries left/top, exits right/bottom
- [ ] Exit priority: right-centre → right-biased → straight-down-if-shortest → repeat per thirds (never over a label)
- [ ] Entry side follows the incoming line (horizontal→left, vertical→top), centred; extra entries shift toward their own line
- [ ] Same-side exits stay distinct (never merge) and number ≤ 3; a straight-line edge keeps the centre
- [ ] Step out one grid step before the first turn (exit AND entry); corner never flush against the glyph
- [ ] Detours go clockwise around any obstacle (node, border, or line)
- [ ] Any overlap with an edge OR a container border → step off by one grid step onto own lane
- [ ] When spacing is tight, widen the corridor — never squeeze runs below one grid step
- [ ] Parallel runs separated by ≥ 1 grid step via explicit waypoints (no shared corridor)
- [ ] Fan-out from one node uses a shared trunk with branches in opposite directions
- [ ] Back-edges exit right / loop / enter left — never exit the side they enter
- [ ] Fan-out from a stacked column leaves via a side corridor, not through the middle icon
- [ ] Row fan-out: each edge turns up in the gap just before its target (not stacked beside the source); own below-row lane per edge
- [ ] Long run's band picked by what else is in it: above a container's first row when free and no top-entry approach crosses the run, else below; overlapping extents on opposite sides
- [ ] Exit band matches the lane side (above→upper, level→centre, below→lower; back-runner outermost)
- [ ] A crowded right face (3+ exits) with one directly-below branch gives that branch the straight bottom drop
- [ ] Back-edge loops on the side its target is on, and drops in a FREE column (never the target's own when stacked above it)
- [ ] Lanes 2 grid steps apart (1 when the band is full), always allocated — never a shared midpoint fallback
- [ ] No long vertical coincides with a container border
- [ ] Every leg explicitly H or V; first leg meets the exit face head-on, last leg the entry face, from a lane one grid step out; no overshoot-and-return (`edge-approach`)
- [ ] Contacts grid-resolved along the face only (never snap the face coordinate)
- [ ] Step sideways into the gap corridor before turning (stair) — no right-angle bend glued to the glyph edge; symmetric for up-turns (step out then rise)
- [ ] Minimise turns; no long vertical run parallel to a node column; a tier-skip takes the one corridor that crosses no fan-out lane
- [ ] Two+ edges leaving one node side use points ≥ a third apart (0.25/0.5/0.75); a third edge moves to another face (bottom)
- [ ] Bottom fan-out exits DOWN first, then steps sideways (stair from the bottom)
- [ ] Parent container bottom/right clears the deepest child footprint by ≥ 1 grid step (grow the parent, don't shrink the child); no flush borders
- [ ] Flow and Legend boxes share one width: sized tight to the longest line (no wrap) by default, or deliberately pinned narrower so they wrap taller on a wide diagram; heights fit each box's real line count
- [ ] Flow and Legend sit in the right margin, past the outermost container and every node footprint, clear of every boundary and node (`legend-placement`)
- [ ] Diagram class declared in companion frontmatter (`flow` default, or `landscape`)
- [ ] `landscape` cross-links a ≤12-node `flow` summary via `summary_of`
- [ ] Any overlay marker (findings/state) is documented in the Legend (shape+color+label)
- [ ] Arrow stubs start just past the source perimeter (exitPerimeter=0), not into the glyph
- [ ] No edge overlaps an unrelated node, a label, or the right-side Flow/Legend blocks
- [ ] Containers pad ≥ 1 grid step around child nodes and nested containers (padding measured against the icon+label footprint, not the bare icon)
- [ ] Container TOP padding reserves the caption strip (30 + 30), so an edge can enter below the caption
- [ ] Every role-bearing node is connected by at least one edge, or carries an overlay marker saying why not (`node-connectivity`)
- [ ] Sibling containers do not overlap — boundaries nest strictly or sit disjoint (no partial overlap); peers in a row share top+height, in a column share left+width
- [ ] External actors and on-premises nodes sit OUTSIDE the cloud boundaries (on-prem in its own boundary)
- [ ] Directional contract: every edge exits its source right/bottom and enters its target left/top (`edge-direction`)
- [ ] Among the legal faces, the one with the fewest crossings is used; converging corridors nest by source position (`edge-crossing-avoidable`)
- [ ] Every edge pins explicit exit/entry contact points — no floating connections (`edge-float`)
- [ ] One edge per corridor: no two unrelated long edges share a straight lane; cross-region runs get their own corridor; shared trunk exempt (`corridor-sharing`)
- [ ] Text/Legend/note boxes set uniform inner padding (spacing*=10) and are sized to content + padding (`text-padding`)
- [ ] One role per distinct service; icon resolved through `mappings/icon-index.json` (CDN≠object-store; GCP CDN→Networking category; OCI via embedded stencil); every icon actually renders in the PNG
- [ ] Icons uniform 78×78 (aspect=fixed); label hugs the icon (footprint = icon size)
- [ ] All on-diagram text ≥ 12px; text/line contrast ≥ 4.5:1; meaning never color-only
- [ ] Edges use open arrowheads (endArrow=open;endFill=0) and ≥ 1pt stroke
- [ ] OCI stencils embedded with baked-in caption stripped and icon scaled square
- [ ] Grid layout: columns step 220, rows step 160; hub adjacent to the data column
- [ ] Raster images carry non-empty alt text
- [ ] Triple present: `.drawio` + `.drawio.png` + `.diagram.md`
- [ ] Exported PNG within its class budget: flow ≤ 1600px / < 500KB, landscape ≤ 3600px / < 2MB; white background, 8px padding
- [ ] Title cell: `<provider> <workload> — <boundary id> / <region> | <date> | vN`
- [ ] Legend block present with all line styles, colors, and change markers
- [ ] Cross-cloud: C4 container, per-profile icons/boundaries, ≤ 12 nodes, labeled edges

