---
inclusion: auto
name: diagram-standards-types
description: Diagram standards part 1 covers source format, orientation, lane order, node limit, diagram classes, C4 layering, taxonomy. Load when choosing a diagram type, class or lane order.
---

# Diagram Standards: Source, Orientation, Lanes, Classes and Taxonomy

Part of the diagram standards; the index and the Quick Checklist are in `diagram-standards.md`.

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
