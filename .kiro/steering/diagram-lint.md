---
inclusion: always
---

# Diagram Lint Ruleset

This file is the **authoritative lint ruleset** for the Rule Engine. The Linter
reads this file to evaluate every diagram and every Markdown document, assigning
each finding a severity of **CRITICAL**, **ERROR**, or **WARNING** (Requirement 7
AC1). It is always on: every agent turn within this workspace inherits these rules
(Requirement 11 AC1).

The Linter is the single quality gate before publication. Given the same inputs,
any conforming agent must produce artifacts that this ruleset evaluates as eligible
for publication.

## Severity Scale

- **CRITICAL** — a safety or data-integrity failure. Blocks publication. Must never
  ship.
- **ERROR** — a standards violation that blocks publication until corrected.
- **WARNING** — a quality concern that is reported but does **not**, on its own,
  block publication.

## Lint Rules

Each rule below has a stable rule name, the condition that triggers a finding, and
the severity the Linter assigns when the condition holds. The Linter evaluates
every applicable rule against every artifact.

| Rule | Condition | Severity | Source |
| --- | --- | --- | --- |
| `node-count` | Too many nodes for the diagram class: `flow` &gt; 12 (ERROR); `landscape` &gt; 30 (WARNING), &gt; 50 (ERROR). | ERROR/WARNING | R7 AC4 / R1 AC4 / diagram-standards Diagram Class |
| `edge-label` | A diagram edge has no non-empty label. | WARNING | R7 AC5 / R1 AC7 |
| `node-quote` | A **non-draw.io** (`.puml`/`.mmd`) node *identifier* contains a space or any character outside `[A-Za-z0-9_-]` and is not enclosed in double quotes. A draw.io cell `value` is display text, not an identifier, so it is never flagged. | ERROR | R7 AC6 / R1 AC6 |
| `legend-present` | A diagram has no Legend, identified structurally (a text cell whose first non-empty line is `Legend`) rather than by any occurrence of the word `legend`. | ERROR | R7 AC7 / R5 AC11 / R1 AC11 |
| `companion-doc` | A `.drawio` file has no matching `.diagram.md` Companion Document. | ERROR | R7 AC8 / R1 AC10 |
| `frontmatter` | A generated KB document breaks the `kb-frontmatter.md` contract: a missing/empty required key, a bad `status` enum, a non-calendar date, an out-of-bound `tags`/`related_docs` list, unparsable YAML, or (KB documents only) a document-structure violation. Each finding names the offending key or constraint. | CRITICAL | R7 AC9 / R8 / R2 |
| `icon-resolved` | A diagram icon is an unresolved placeholder, or a `resIcon`/`grIcon`/`azure2`/OCI-slug reference is an unknown id per the committed manifests (`aws4-icons.json`, `azure2-shapes.json`, `oci-stencil-digests.json`). | ERROR | R7 AC10 / R2 AC8 / R4 AC5 |
| `container-style` | A Boundary / Network Boundary container that is recognised as one of its provider's declared containers (by its AWS `grIcon`, else its `shape`/`image`/`rounded`/`dashed`/`fillColor`/`dashPattern`/`strokeWidth`/`align`/`verticalAlign` signature, against `containers.*.style` in `mappings/<provider>-icons.yaml`) is drawn with a different `strokeColor` or `fontColor` — e.g. an AWS Account group painted Squid Ink `#232F3E` instead of `#CD2264`. The provider is the title cell's first token (all five for a multi-cloud title); an unrecognised container and an `overlay=` cell are skipped. | ERROR | provider-profiles Per-Provider Container Conventions / Brand Palette |
| `secret-safety` | A snapshot file (any text file under `inventory-*`, not only `.json`) carries a secret detected from parsed content — a credential-suffixed key or a secret-shaped value; `[REDACTED]` and `SecureString`/public-cert metadata are not flagged, nor are AWS idempotency / pagination tokens (`ClientToken`, `LockToken`, `NextToken`, `IdempotencyToken`, `ContinuationToken`, `NextContinuationToken`, `PaginationToken` — opaque request ids on the `METADATA_KEYS` allow-list; a secret-shaped value under one is still flagged, 1.13.0). | CRITICAL | R7 AC11 / R3 |
| `title-versioned` | A diagram title cell has no version identifier or no date, matched structurally against the full title format (not a `vN` token appearing anywhere). A companion with `design_time: true` may omit the `— <boundary> / <region>` part (date and `vN` still required). | WARNING | R7 AC12 / R5 AC9 / R1 AC11 |
| `mermaid-type` | Mermaid is used for a diagram type other than sequence, flow, or state. | WARNING | R7 AC13 / R1 AC2 |
| `flow-legend` | A diagram uses numeric flow markers on edges but has no `Flow` legend cell covering every marker (reason `uncovered-markers:<N,...>`, offenders `marker-<N>`). A Flow cell carrying the `see companion` pointer (`flow_steps='document'`), or no Flow cell at all, is covered by the companion's `## Flow` section (else a sibling `.flow.md`). **ERROR on both classes** when the steps are written nowhere — no Flow cell and no companion section (reason `flow-steps-missing`, 1.13.0). | WARNING/ERROR | diagram-standards Numbered Flow Legend |
| `edge-routing` | A diagram edge is not orthogonally routed, crosses a node icon, shares a corridor with a parallel edge, overlaps a label/legend, or two edges leave/enter one node side on the same contact point. **Raised to ERROR** when an edge's run cuts through a node icon — an unrelated node (`*-through-*`) or its own target reached from the wrong side (`pierces-target-*`), or a first leg that leaves its exit contact back into its OWN source glyph (`pierces-source-*`, 1.13.0 phase 3). | WARNING/ERROR | diagram-standards Edge Routing |
| `container-padding` | A container border sits flush against or straddles a child node (no grid-step padding), reason `padding`; or (1.13.0) a member node's caption, at its real text width (7.0px/char), runs past the left/right border of the tightest container holding its icon, reason `caption-outside-container`. The vertical-spill test skips a node marked `external=1` or whose scope is `global` (an edge service above the account is not a spilled tier). A node whose caption prints over a container's caption text is reported under reason `node-caption-over-container-caption` (FB-HM-4; always a WARNING, also on `landscape`). Raised to ERROR for `landscape`. | WARNING/ERROR | diagram-standards Container Padding |
| `container-dead-space` | A Boundary container is sized far larger than its direct children: its area exceeds the summed child footprint-plus-padding demand by more than a calibrated ratio: **2.5** for an outer (top-level) Boundary that no other container encloses (reason `outer-dead-space`), **5.0** for a nested one (reason `dead-space`), each set above the sparsest legitimate corpus tier. The mirror of `container-padding` (which checks the minimum clearance). Advisory on both classes; a childless container is skipped. | WARNING | diagram-standards Container Padding |
| `canvas-quality` | A lint-clean diagram that nonetheless wastes the canvas or runs a wild aspect (Theme 25). `aspect-ratio:<w>x<h>=<r>` when the canvas bounding box is wider/taller than **2.6**:1 (above the widest shipped golden, 2.45); `empty-rectangle:<w>x<h>=<pct>%` when the **largest empty rectangle** on the canvas (obstacles: every node icon + caption, every outer container, every text cell) covers more than **25%** of the canvas bbox (every shipped golden is at most 21%). Recalibrated in 1.10.12 (WS6): the old `canvas-utilization` coverage test (summed outer-boundary + uncontained icon area under 25%) flagged an evenly spread context diagram of bare icons and passed a canvas with one large void. Separate from relationship lint: it asks "is there a hole a reader takes for missing content, is the aspect sane". Pure canvas geometry; advisory on both classes. | WARNING | diagram-standards Canvas quality (Theme 25) |
| `container-caption-overflow` | A Boundary container's caption (longest line x 7.0px/char + the style's `spacingLeft` + `spacingRight` + 2 x `spacing`) is **wider than the box**, so the text runs past the border (reason `caption-overflow:+<px>`). **ERROR on both classes** when the part outside the box prints over a node's icon or caption (reason `caption-overprints-node:+<px>`; offenders = the container, then the nodes). New in 1.10.12 (WS6, C4). | WARNING/ERROR | diagram-standards Container Padding (a container holds its caption) |
| `sibling-size-uniformity` | Sibling Boundary containers (same tightest parent) aligned in a column (left edges within one grid step) or a row (tops within one grid step) that hold the **same number of node columns** differ in width, or the **same number of node rows** differ in height, by more than one grid step. Reason `<col or row>@<x or y>:<width or height>-spread:<px>`. New in 1.10.12 (WS6, C8). | WARNING | diagram-standards Container Nesting (one slot pitch per sibling group) |
| `min-font-size` | A diagram carries on-diagram text below the 12px minimum font size. | WARNING | diagram-standards Accessibility & Contrast |
| `grid-alignment` | A diagram node's absolute x or y is not a whole multiple of the grid step (default 10). | WARNING | diagram-standards Layout Geometry |
| `node-overlap` | Two diagram node icon boxes overlap (intersecting rectangles), reason `overlap`; or (1.13.0) one node's caption, at its real text width, overlaps the other's caption or icon while the icon-width footprints clear, reason `caption-overlap`. | WARNING | diagram-standards Layout Geometry |
| `arrow-style` | A diagram edge uses a filled/heavy arrowhead (or an unspecified head that defaults to filled), or a stroke width below 1pt. | WARNING | diagram-standards Accessibility & Contrast |
| `edge-bidirectional` | A diagram edge is double-headed: its style sets both a non-`none` `startArrow` and a non-`none` `endArrow`. Draw a two-way relationship as two single-ended edges instead. | WARNING | diagram-standards Edge Routing (no double-headed arrow) / R1 |
| `node-label-length` | A service-node label exceeds the length cap: more than 4 words or more than 40 characters. Node labels stay short (the service name); explanation goes in a `callout`. Legend/Flow/title/callout text cells are not node labels and are exempt. | WARNING | diagram-standards Overlay Vocabulary (short labels + callout) / R2 |
| `ip-range` | On-diagram text in a Network_Diagram carries a public IP literal (a routable global IPv4/IPv6 that is neither a documentation range — 192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32 — nor private). Only a Network_Diagram (`landscape` class OR companion `diagram_type` in network/infrastructure/deployment) is evaluated. | WARNING | diagram-standards Documentation IP Ranges / R3 |
| `access-aggregation` | An access diagram (companion `diagram_type` resolves to `TypeProfile.lint_profile == access`) whose drawn node count exceeds the access profile's `node_cap` (default 12) — it was not collapsed into a small `principal → policy → resource` graph. Only an access diagram is evaluated; every other diagram is unaffected. Raised to ERROR for `landscape`. | WARNING/ERROR | diagram-standards Diagram Class / R7 AC3 |
| `data-classification` | A dataflow diagram (companion `diagram_type` resolves to `TypeProfile.lint_profile == dataflow`) names a data store flagged as PII (`pii`/`personal`/`gdpr`/`pci`/`phi`/`sensitive`/`ccpa`) with no classification marker (`encrypted`/`classified`/`confidential`/`restricted`/`tokenized`/`anonymized`/`redacted`/`public-data`). Only a dataflow diagram is evaluated; every other diagram is unaffected. Raised to ERROR for `landscape`. | WARNING/ERROR | diagram-standards Diagram Class / R8 AC3 |
| `orphan-landscape` | A `landscape`-class diagram declares no valid `summary_of` cross-link to a `flow` summary. | ERROR | diagram-standards Diagram Class |
| `summary-of-unresolved` | A `landscape`'s `summary_of` names no sibling file in the diagram's own directory, or names a file in another folder (reason `summary-of-unresolved:<value>`). | WARNING | diagram-standards Diagram Class |
| `unknown-diagram-class` | The companion's `diagram_class` is neither `flow`, `landscape`, `slide`, `topology` nor `comparison`, so it is read as `flow` (reason `unknown-diagram-class:<value>`). | WARNING | diagram-standards Diagram Class |
| `panel-node-count` | A `comparison` diagram has a panel (an outermost Boundary container) with more than 12 nodes (reason `panel-over-cap:<id>=<n>>12`, offenders the panels over the cap), or fewer than two panels holding nodes (reason `panels-missing:<n>`). Inert on every other class. 1.20.0, opt-in. | WARNING | diagram-standards Topology and comparison classes |
| `slide-config` | A `diagram_class: slide` companion's `slide:` block is malformed: an unknown key, a missing `figure_width_in`, a non-positive number, a bad `aspect` pair or `title` mode (reason `slide-config:<reasons>`). Inert on every other class. 1.20.0, opt-in. | WARNING | diagram-standards Slide class |
| `slide-width` | A `slide` diagram's canvas (the `content_bbox` width, hidden cells excluded) is wider than `slide.max_model_width` (default 1600 px; reason `slide-width:<w>><max>`). 1.20.0, opt-in. | WARNING | diagram-standards Slide class |
| `slide-aspect` | A `slide` diagram's canvas width / height is outside `slide.aspect` (default 1.6 to 2.4; reason `slide-aspect:<w>x<h>=<ratio>:range-<lo>-<hi>`). 1.20.0, opt-in. | WARNING | diagram-standards Slide class |
| `slide-min-pt` | A text on a `slide` diagram prints below the slide minimum: `pt = fontSize * figure_width_in * 72 / model_width`. Node captions, container captions and edge labels are judged against `min_pt` (default 10), the Flow / Legend text cells against `furniture_min_pt` (default `min_pt - 2`); offenders are the cell ids, reason `slide-min-pt:<worst pt>`. Skipped when the block has no `figure_width_in`. 1.20.0, opt-in. | WARNING | diagram-standards Slide class |
| `slide-caption-wrap` | A container caption on a `slide` diagram is wider than its box at its own font size, so it wraps or runs past the border (reason `slide-caption-wrap:+<px>`). Uses the font-aware caption metric of `container-caption-overflow`, scoped to the class. 1.20.0, opt-in. | WARNING | diagram-standards Slide class |
| `overlay-legend-coverage` | A diagram carries an overlay marker (findings/state vocabulary) whose term does not appear as a whole token in a Legend line. **ERROR since 1.14.0** (was WARNING): a marker the Legend does not explain is a reader-facing defect. | ERROR | diagram-standards Overlay Vocabulary / R1 AC12 |
| `emphasis-legend-coverage` | A cell carries an `emphasis=<term>` token (`muted` or `highlight`, opt-in) whose term is not a whole Legend token and whose `emphasislabel` (4+ characters, if any) is not one whole Legend segment (reason `undocumented-emphasis:<terms>`). Inert without an `emphasis=` token. | WARNING | diagram-standards Overlay Vocabulary |
| `flow-steps-off-canvas` | A `flow`-class diagram of 12 steps or fewer keeps its Flow steps only in the companion (`flow_steps='document'`): the steps were read from the companion (`flow_source == companion`) rather than from a Flow cell on the canvas (reason `flow-steps-off-canvas:<n>`). A landscape or other class, a diagram that draws its steps, and a list of more than 12 steps are unaffected (1.20.0). | WARNING | diagram-standards Numbered Flow Legend (Index on-canvas, detail in the companion) |
| `overlay-rendered` | The Legend and the canvas disagree about an overlay (1.14.0, RE-FB-001): the Legend **defines** a shaped overlay term (a line where the term is one whole side of an `=`, e.g. `Dashed red = spec-required-not-deployed` or `standby = passive peer`) that no cell carries (reason `legend-overlay-not-drawn`, offenders = the terms), or a node carries a shaped overlay term (`standby`, `supporting`, `unconfirmed`, `no-known-caller`, `spec-required-not-deployed`, `observability-overlay`) with no `overlayring-<id>` cell (reason `overlay-not-rendered`, offenders `<node>:<term>`). A term only mentioned in prose is not a definition. | ERROR | diagram-standards Overlay Vocabulary |
| `indistinguishable-role-glyphs` | Two or more **different** roles on one canvas draw the same glyph, or near-identical ones (the mapping's `glyph_family`), and at least two of those roles carry no role badge (`rolebadge-<id>`), so only their captions separate them (1.14.0, RE-FB-002). Judged from the `role=<name>` token `build_diagram` emits for a role whose family has another role on the canvas; one unbadged role per family reads by elimination and is allowed. Reason `look-alike-glyphs`; offenders `<family>:<role>(<nodes>)`, one per family. | WARNING | asset-packs Role badges / diagram-standards Icon Fidelity |
| `exit-thirds` | A node fans out **more than three** edges on one side, or two same-side exits sit closer than ~⅕ of the side (they merge into one doubled line). **Raised to ERROR** when two exits share the **exact same** contact point (identical `exitX` and `exitY`, reason `<side>-exits-identical(...)`, reported first; 1.13.0 implements the escalation). | WARNING/ERROR | diagram-standards Label-safe exits |
| `entry-thirds` | **More than three** edges arrive on one target face, or two arrivals on one face sit closer than ~⅕ of the face (they stack on one contact point — the entry-side mirror of `exit-thirds`). Raised to ERROR for `landscape`; two arrivals on the **exact same** contact point (reason `<face>-entries-identical(...)`, 1.13.0) are an ERROR on **both** classes. | WARNING/ERROR | diagram-standards Label-safe exits |
| `container-overlap` | Two sibling (non-nested) Boundary/Network-Boundary containers overlap. Raised to ERROR for `landscape`. | WARNING/ERROR | diagram-standards Container Nesting |
| `edge-direction` | An edge with explicit contact points does not exit its source right/bottom and enter its target left/top. Raised to ERROR for `landscape`. | WARNING/ERROR | diagram-standards Edge Routing (directional contract) |
| `text-padding` | A filled+stroked text/legend/note box does not set uniform inner padding (`spacing{Left,Right,Top,Bottom}`). | WARNING | diagram-standards Text-box Padding |
| `text-contrast` | A labelled cell's `fontColor` (default `#000000`) has a WCAG 2.x contrast ratio below **4.5:1** (**3:1** for large text: `fontSize` ≥ 18, or ≥ 14 with `fontStyle` bold) against its backdrop: the `labelBackgroundColor`, else for a label drawn inside its shape the `fillColor`, else the base backdrop (the nearest filled parent container, else the page background: `mxGraphModel@background`, white when absent or `none`). A colour that is not `#RGB` / `#RRGGBB` / a basic CSS name (`default`, `light-dark(...)`, unknown), or `textOpacity` below 100, skips the cell. Reason `text-contrast:<ratio><<min>`. Advisory on both classes. | WARNING | diagram-standards Accessibility & Contrast |
| `line-contrast` | An edge's `strokeColor` (default `#000000`) has a contrast ratio below **3:1** against its backdrop (WCAG 1.4.11). The backdrop is the page background (white when absent or `none`) or the nearest filled parent container. An unresolvable colour skips the edge. Reason `line-contrast:<ratio><3`. **ERROR on both classes** (1.18.0; `text-contrast` stays WARNING). | ERROR | diagram-standards Accessibility & Contrast |
| `companion-elements` | On a `flow` diagram with a companion `.diagram.md`: a node label the companion body never mentions, or (only when the companion cites marker numbers) a Flow step an edge marker refers to that it neither cites nor quotes. "Appears" is defined in the rule detail. A `landscape` is not judged; no companion is `companion-doc`'s finding. Offenders: node cell ids and `step-<N>`. Reason `labels-missing:<n>` and/or `steps-missing:<N,...>`. | WARNING | diagram-standards The Mandatory Artifact Triple |
| `node-naming` | Two nodes with the same normalised label under one container (reason `duplicate-labels:<labels>`), or a diagram whose multi-word or identifier labels use two or more casing styles (reason `mixed-casing:dominant=<style>`; offenders are the nodes outside the most frequent style). Advisory on both classes. | WARNING | diagram-standards Mandatory Edge Labels / Overlay Vocabulary |
| `colour-blind` | Two semantic colours (edge strokes, overlay rings, overlay-marked boxes) that are distinct to normal vision (CIE76 ΔE ≥ 25) but merge (ΔE < 10) under a simulated protanopia, deuteranopia or tritanopia (Machado 2009, severity 1.0), and whose cells share every redundant channel: dash style, stroke width, arrowheads, a non-numeric label. Reason `colour-blind:<deficiencies>:<hex>~<hex>`. Advisory on both classes. | WARNING | diagram-standards Accessibility & Contrast (never colour alone) |
| `edge-protocol` | An edge whose endpoints sit in different Boundary container sets (it crosses a VPC, subnet, account, region or trust-zone border) and whose label, or the Flow step its numeric marker points at, names no protocol (HTTPS, gRPC, SQL, TCP, ...). `peering` / `callout` labels and container-endpoint edges are exempt. Reason `no-protocol:<n>`. Advisory on both classes. | WARNING | diagram-standards Mandatory Edge Labels |
| `edge-bends` | An edge with more than **5** direction changes (the shipped examples peak at 4). Reason `bends-over-5:max=<n>`. Advisory on both classes. | WARNING | diagram-standards Edge Routing (minimise turns) |
| `back-edges` | At least **3** edges, and more than **a third** of the routable edges, run against the flow axis (target wholly left of its source; wholly above it for a network / deployment / infrastructure / resilience diagram). Shipped examples peak at 29%. Reason `back-edges:<n>/<total>`. Advisory on both classes. | WARNING | diagram-standards Edge Routing (back-edges) |
| `stale-diagram` | The companion's `next_review_date` is before the date injected by the caller (`--today`, default today's local date, resolved only in the CLI). With no injected date the rule is silent. Reason `next-review-date:<review><<today>`. Advisory on both classes. | WARNING | kb-frontmatter (`next_review_date`) |
| `corridor-sharing` | Two unrelated long edges run in the same straight horizontal/vertical corridor (same grid line, overlapping extent). | WARNING | diagram-standards Edge Routing (one edge per corridor) |
| `edge-float` | An edge declares no explicit exit/entry contact point (floats its connection to the perimeter router). Raised to ERROR for `landscape`. | WARNING/ERROR | diagram-standards Edge Routing (no-float on landscape) |
| `edge-crosses-label` | A routed edge's polyline crosses an **unrelated node's label band** (the caption strip drawn beneath the icon, as wide as its text at 7.0px/char and never narrower than the icon), i.e. a corridor runs through a service name (reason `crosses-label-band`). **New in 1.10.12 (WS2):** a bottom drop that strikes the name under its **own** icon is no longer exempt — it is reported under the distinct reason `edge-crosses-own-label`. | WARNING | diagram-standards Edge Routing (corridors clear the label band) |
| `edge-crosses-container-label` | A routed edge's polyline runs **along a Boundary container's top caption band** (a corridor slicing a `vpc-…`/`az-…` label). The caption width is sized from its text, so a run clearing a short caption is not flagged; only a long horizontal run along the caption trips. **Caption-overflow escape (guidance, Theme 3):** when a MANDATED long caption (e.g. `provider account / region`) is attached to a boundary that is *necessarily* small (a single-node boundary), the caption text overflows the box on both sides, so an unavoidable top-entry crossing is a caption-overflow artifact, not a routing defect — treat it as an accepted WARNING rather than re-routing into a worse finding (a 4th left-face entry → `entry-thirds`) or shortening a required caption. The sanctioned structural fix is a **wrapped / two-line boundary caption** so it no longer overflows horizontally; until the builder emits one, the overflow crossing is the lesser evil. (Guidance only — no change to the WARNING condition.) **1.13.0:** the caption extent is `text_metrics.container_caption_extent` (the style's `spacingLeft` + 2 x `spacing` + longest line x 7.0px), **not capped at the box width**, so the part of a caption that runs past its border is judged too; and a decorative `flowgroup-*` / `bandgroup-*` caption strip (22 / 28px) is judged the same way (offender `group:<id>`). **1.13.0 phase 3 (item 6, F1):** the group exemption is scoped to a member's own **final approach leg** — the single segment incident to the in-group endpoint, which must cross the caption band to reach its member. A member edge that RUNS ALONG the group caption (06 e8 lti→Atlas, 07 e7 through "Async") is now flagged like any other route; only the clean drop/entry into the member is exempt. | WARNING | diagram-standards Edge Routing (adaptive routing / corridors clear the caption) |
| `edge-crosses-container` | A routed edge's polyline passes **through the interior of a Boundary container that neither endpoint belongs to** — e.g. a fan-out from a VPC-scoped node to a regional node outside the VPC that dips into the VPC band. A container either endpoint is inside (a legitimate border crossing to enter/leave) is exempt, as is a parent of such a box. The stronger companion to `edge-crosses-container-label`, which guards only the top caption strip. | WARNING | diagram-standards Edge Routing (route around a container, not through it) |
| `edge-on-container-border` | A routed edge has a **long, axis-aligned leg that coincides with a Boundary container border** it does not belong to — a grid-aligned corridor (a whole grid multiple) allocated beside a non-grid-aligned container edge lands **strictly closer than one grid step** to it (1.13.0; 4px before) and reads as riding the border — exactly one grid step away is the sanctioned lane. The layout solver still scores the 4px reach (`SOLVER_BORDER_RIDE_TOL`), so the tighter reach is advisory lint only. A *parallel*-ride test (a vertical leg is judged only against left/right borders, a horizontal leg only against top/bottom), so a leg that merely crosses a border to enter/leave is never flagged; there is no endpoint-inside exemption because a run parallel to and coincident with a border reads as part of it even when one endpoint sits inside the box. | WARNING | diagram-standards Edge Routing (a long vertical never coincides with a container border) |
| `geometric-containment` | A node drawn geometrically INSIDE a Boundary it is not a structural **member** of (Theme 27) — the "lint-clean but structurally wrong" class, e.g. an external peer-account node packed inside the account box. Membership is structural (Wave C: a node parented to a boundary id is a member; a flat node parented to the root layer whose icon box falls fully inside a boundary is a non-member interloper). A member is never flagged; a node outside every boundary is never flagged. **ERROR on `landscape` and on a network diagram** (a hidden non-membership is a correctness failure), WARNING otherwise. | WARNING/ERROR | diagram-standards Service Scope Placement / Container Nesting |
| `scope-placement` | A node drawn geometrically inside a boundary **stricter than its EFFECTIVE role scope allows**, independent of the declared container (1.11.0 ITEM A): a global/edge service inside a region/VPC (`global-in-region`), a regional managed service inside a VPC/network boundary (`regional-in-vpc`), a VPC-scoped service outside **every** VPC (`vpc-scoped-outside-vpc`), an external actor/system inside the account (`external-in-account`), or a VPC-edge device (IGW / NAT / VPN / Transit gateway / egress-only IGW) inside a PRIVATE subnet (`edge-service-in-subnet`, 1.13.0; a `public_subnet` and the VPC level outside every subnet are allowed homes). Effective scope = the node's `scope=` style-token override else its role → `ROLE_SCOPE` (the role recovered from the node's `image=`/`resIcon=` icon reference via the committed `icon-index.json` reverse map); a node whose scope is not resolvable, or that sits only inside a container matching no declared `containers.*.style`, is **not judged** — the rule never invents a scope, so the clean corpus is inert except where it catches a real defect. A **WAF** is judged by its effective scope: WAF-on-CloudFront (default `global`) inside a region fires `global-in-region`; WAF-on-ALB (`scope=regional`) is fine in the region and fires `regional-in-vpc` only inside the VPC. An **external** node OUTSIDE the account raises nothing (R2-2). **Provider-aware (1.13.0):** when the title names exactly ONE provider, a node's ROLE is also judged against that provider's Service Scope table (`profiles/service-scope.yaml`): a role listed `outside_vpc` (e.g. AWS S3 / SQS / Secrets Manager / Bedrock, Azure SQL DB) inside a network boundary fires `regional-in-vpc`, and a role listed `network` (e.g. AWS EC2 / RDS / ElastiCache / ALB) outside every drawn network boundary fires `vpc-scoped-outside-vpc`. VPC-attachable serverless functions (AWS / Azure / OCI), file systems and managed Kubernetes clusters (regional control plane + VPC workers) are deliberately not listed; a multi-cloud / unknown title, `generic` / `kubernetes`, and an icon shared by roles with disagreeing provider scope are not judged by role. Complements the `layout()` SpecError, which catches only the DECLARED-container case. ERROR on a network diagram (companion `diagram_type` network/infrastructure/deployment OR `diagram_class` landscape); WARNING otherwise. Lint-only (NOT in `rule_violations` / the solver oracle). | WARNING/ERROR | provider-profiles Service Scope Classification / diagram-standards Service Scope Placement |
| `edge-escapes-container` | A routed edge whose two endpoints share a Boundary container **leaves that container's interior** — a run stepping out of the innermost box holding both endpoints into the strip between a region and its account, or out of the account into the right margin. An edge whose endpoints share no container (an external actor, a cross-cloud hop) is not judged. New in 1.10.6: the engine minimises it in its scored objective, so engine output never trips it; published as a WARNING so a hand-authored diagram is held to the same standard. | WARNING | diagram-standards Edge Routing (route around a container, not through it) |
| `edge-crosses-legend` | A routed edge runs **through, or along within one grid step of, a `Flow` / `Legend` box**. `edge-routing` always described keeping edges clear of the right-side furniture but never read the text boxes, so a run riding the Flow box's left border linted clean. New in 1.10.6. | WARNING | diagram-standards Edge Routing (no edge–label / edge–legend crossings) |
| `edge-crosses-title` | A routed edge runs **through, or along within one grid step of, the reserved title band** at the top of the canvas (the `title` text cell). A run routed above the top node row overdraws the title and makes it hard to read. New in 1.10.10 (Theme 26). | WARNING | diagram-standards Edge Routing (title keep-out band) |
| `edge-jog` | An edge between two **directly facing** nodes (the next node on the same row, or directly below in the same column, with nothing between) is drawn with a **jog** instead of one straight segment (`level-jog` / `drop-jog`). A straight line is the most readable route, so a directly-opposite target keeps it and the siblings spread around it. New in 1.10.6. | WARNING | diagram-standards Edge Routing (straight line keeps the centre) |
| `node-connectivity` | A role-bearing node is drawn with **zero incident edges** and carries no overlay marker explaining why. Boundary containers and text cells are not nodes and are exempt. | WARNING | diagram-standards Inventory completeness → diagram |
| `legend-placement` | A `Flow` / `Legend` box does not sit in the **right margin**, at least one grid step past the outermost container's right edge, or overlaps a Boundary container, or is drawn over any node's icon or caption (`overlaps-node-<id>`). A box whose top is at least one grid step below every container and node footprint (the below-body block, 1.10.12 WS6) is not judged against the right margin. **Raised to ERROR on both classes** for `overlaps-node-<id>`. | WARNING/ERROR | diagram-standards Reserve the right margin for Flow/Legend |
| `edge-approach` | Two consecutive points of a route are not axis-aligned (`diagonal-leg`), or the leg touching a contact does not meet its face head-on (`exit-leg-…` / `entry-leg-…`). | WARNING | diagram-standards Every leg is explicitly axis-aligned |
| `parse-error` | A `.drawio` file does not parse as XML, a Diagram_Page cannot be decompressed, geometry construction raises, or the document declares a DTD / entity. All other rules are skipped for that artifact. | ERROR | R1 AC8 / R1 AC9 |
| `edge-endpoint` | An edge references a non-existent `source`/`target`, or has neither (`missing-source`, `missing-target`, `dangling-source:<id>`, `dangling-target:<id>`). Raised to ERROR for `landscape`. | WARNING/ERROR | R1 AC10 / diagram-standards Never leave an edge endpoint detached |
| `source-format` | A diagram is authored in a non-canonical source (`.puml` / `.mmd`); draw.io is the only publishable diagram source (D1). | ERROR | R10 AC3 / diagram-standards Source Format |
| `marker-collision` | Two edge flow-markers (the numbered labels) render closer than the merge threshold (`MARKER_MIN_SEP` = 24px) and overprint into one number. offenders = the colliding edge ids. Companion to the deterministic marker de-collision pass (`orthogonalise.resolve_marker_collisions`). **1.10.7:** a marker whose anchor lies within one grid step (`MARKER_EDGE_CLEARANCE` = 10px, strict) of a **different** edge's segment, so that edge's line strikes the number, is reported with reason `marker-on-edge-<id>`. | WARNING | diagram-standards Numbered Flow Legend / edge-hygiene 1.10.5 B1 |
| `marker-label-collision` | A numbered flow-marker's rendered anchor falls inside a node's caption rectangle (centred under the icon, as wide as its text at 7.0px/char), so the number overprints the service name (reason `marker-on-caption`); **new in 1.10.12 (WS7)** the anchor falling inside the node's 78×78 icon box is reported under reason `marker-on-icon`. offenders = the marker edge and the node. **1.11.0 ITEM C:** **ERROR** on a network / component / flow diagram (where a numbered flow is read), **WARNING** on a landscape inventory / other classes. | WARNING/ERROR | diagram-standards Numbered Flow Legend / hotfix 1.10.7 |
| `marker-on-container-border` | A numbered flow-marker's rendered anchor falls strictly closer than `MARKER_BORDER_CLEARANCE` = 16px (the 10px badge radius + 6px; 1.13.0, one grid step before) to a Boundary container's left / right / top / bottom border — and within that border's extent along its axis — so the number overprints the account / VPC frame (reason `marker-on-border`). The container-border sibling of `marker-label-collision` (a marker on a node caption) and `marker-on-icon` (a marker on a node glyph); modelled on `edge-on-container-border` (a marker point, not a long leg, rides the border). **1.13.0 phase 3 item 17 (F3):** a NON-numeric **text** edge label (a `peering` leg label, a descriptive label) that rides a border is reported under the same rule — its centred text box (`geometry.text_label_boxes`, width = 7.0px/char) vs the border (a rectangle-vs-line test), via `geometry.check_text_label_on_container_border` (08's `peering` leg label printed exactly on the account border). offenders = the marker/label edge and the `<container>.<side>`. Lint-only (NOT in `rule_violations` / the solver oracle). New in FEAT-001. **1.11.0 ITEM C:** **ERROR** on a network / component / flow diagram, **WARNING** on a landscape inventory / other classes. | WARNING/ERROR | diagram-standards Numbered Flow Legend / Edge Routing (a long vertical never coincides with a container border) |
| `edge-crossing-excess` | The diagram's edge-crossing count exceeds a per-diagram cap proportional to the edge count (`ceil(0.25 × E)`), reason `crossings-over-cap:X/E`. **Hard cap (1.10.7):** on a `landscape`, more than `0.5 × E` crossings is an **ERROR** (reason `crossings-over-hard-cap:X/E`) — the routing has collapsed. offenders = the crossing edge-id pairs. Uses the same crossing detection `route_cost` minimises. | WARNING/ERROR | diagram-standards Edge Routing (minimise crossings) / edge-hygiene 1.10.5 B2 |
| `edge-crossing-avoidable` | A crossing that a **single legal face swap** removes: one edge of a crossing pair, re-routed onto another legal exit/entry face pair (exit right, or bottom from a source with no caption; entry left/top) with a stub + one-lane route, lowers the crossing count **without adding a routing finding** (no icon, caption, text box, foreign container or container caption crossed; no shared corridor, border ride, detour hook; no new oracle finding). Reason `avoidable:<removed>/<crossings>`; offenders = the edges whose swap removes it. The same test (`crossing_repair.avoidable_crossings`) the engine's final crossing-repair pass and the `Xav` metric use. New in 1.10.12 (WS3). | WARNING | diagram-standards Edge Routing (crossing-aware contact selection) |
| `collinear-edges` | Two **unrelated** edges whose parallel legs (each at least two grid steps long) sit **under two grid steps apart** with overlapping extents, so the two lines read as **one** (the one-line illusion, defect C5). A sanctioned **fan-out / fan-in trunk** — both edges LEAVE (or both ENTER) a shared node — is exempt whether or not the legs meet at a point: **1.13.0 phase 3 (item 11, F16)** the exemption also covers two same-source (same-target) legs on **one face** held apart on distinct bands by `exit-thirds` / `entry-thirds` (so they run parallel but never share a contact), e.g. the 08 IGW fan-out, NAT fan-in, RDS fan-in and CloudFront origins. A gap a node icon visibly terminates is exempt too. **Kinds (1.13.0, `geometry.collinear_edge_findings`):** `end-to-end-merge` — two edges sharing no endpoint whose legs do not overlap but whose facing ends are within `COLLINEAR_GAP` (two lines reading as ONE continuous edge), an **ERROR on `landscape`** carried on its own hit; `cross-source-overlap` (1.14.0, RE-FB-003) — two edges with a **different source AND a different target** whose parallel legs overlap by at least `CROSS_SOURCE_OVERLAP_MIN` (10px) on one line, so the reader cannot tell which source feeds which target, an **ERROR on both classes**; `pass-through-illusion` — an in-edge and an out-edge meeting at the node on one line (the flow reads as passing straight through); `collinear` — the rest. Reason `<kind>:<pairs>` per kind; offenders = the two edge ids of each pair. The same pairs (`geometry.collinear_edge_pairs`) the `col` metric and the engine's collinear-shift pass (`collinear_repair`) use, so what lint flags is what the engine tries to separate. New in 1.10.12 (WS8). A same-node fan-out / fan-in pair stays exempt only near the node: legs that run side by side (under two grid steps apart, not joined at one point) for more than six grid steps are reported under reason `fan-trunk-long:<pairs>` (FB-HM-12; WARNING, lint-only, the engine's repair passes do not read it). | WARNING/ERROR | diagram-standards Edge Routing (one edge per corridor) |
| `marker-on-group-border` | A numbered flow-marker's rendered anchor falls strictly closer than `MARKER_BORDER_CLEARANCE` (16px) to the frame of a decorative `flowgroup-*` / `bandgroup-*` box (reason `marker-on-group-border`; offenders = the marker edge and `<group>.<side>`). The group sibling of `marker-on-container-border`; the engine's marker slide (`resolve_marker_collisions` phase 3) clears group frames too. New in 1.13.0. | WARNING | diagram-standards Numbered Flow Legend |
| `marker-on-container-caption` | A numbered flow-marker's rendered anchor falls inside a Boundary container's left-aligned caption text box (`container_caption_geom`, inclusive with `AXIS_EPS`), so the step number overprints the account / VPC / subnet name (10's marker 4 on the `private-app 1a` caption, marker 9 on the Atlas peer caption). The caption sibling of `marker-on-container-border` (box border), `marker-label-collision` (node caption) and `marker-on-icon` (node glyph). offenders = the marker edge and the container id. Lint-only (NOT in `rule_violations` / the solver oracle), like the other `marker-*` rules. The engine's marker slide (`resolve_marker_collisions` phase 4) moves such a marker off the caption, and phases 2–3 never slide a marker ONTO one. New in 1.13.0 phase 3 item 16. **ERROR** on a network / component / flow diagram, **WARNING** on a landscape inventory / other classes. | WARNING/ERROR | diagram-standards Numbered Flow Legend / provider-profiles Per-Provider Container Conventions |
| `companion-marker-ref` | The companion prose (outside `## Flow`, fenced code and backticks) cites a marker number (`(10)`, `marker 7`, `step 3`, `flow 2`) that is neither a Flow step nor an edge label. Only judged when the diagram has numeric markers. Reason `unknown-marker:<n,...>`; offenders `marker-<n>`. New in 1.13.0 (phase 3). | WARNING | diagram-standards Numbered Flow Legend |
| `supporting-data-edges` | A node marked `overlay=supporting` (an ops / observability service declared NOT a data-flow step) carries at least one edge whose label is a numbered flow marker (reason `supporting-carries-data-edges`) or any other non-empty label except `peering`/`callout` (reason `supporting-carries-labelled-edge`, phase 3); offenders = the node, then the edges. Either the node is a real step (drop the overlay) or the edge is not a data flow (drop it; describe it in a callout). New in 1.13.0. | WARNING/ERROR | diagram-standards Overlay Vocabulary (`supporting`) |
| `flow-step-undrawn` | A numbered `Flow` step (`N.` / `N)`) is carried by **no edge** as its marker, so the step is described but not drawn and its node may lose its only relationship. A step that is deliberately context-only carries `(not drawn)` in its Flow line and is exempt. Reason `undrawn-steps:<N,...>`; offenders = `step-<N>`. The reverse of `flow-legend`. New in 1.10.12 (WS5). | WARNING | diagram-standards Numbered Flow Legend / Inventory completeness → diagram |
| `graph-islands` | A `landscape` whose connected nodes split into **more than one connected component** (islands with no edge between them). Edge-less nodes (`node-connectivity`'s) and overlay-marked nodes (`standby`, `supporting`) are left out. Reason `islands:<components>`; offenders = the nodes outside the largest component. Landscape only. New in 1.10.12 (WS5). | WARNING | diagram-standards Inventory completeness → diagram (drawing is not relating) |
| `detour-hook` | An edge's routed (Manhattan) length exceeds `2.5 ×` the straight Manhattan distance between its contacts — it loops out and back instead of going where it is going. offenders = the edge id. An edge that leaves the bounding box of its two contacts by six grid steps or more on two or more sides, a loop the directional contract forces between far-apart endpoints, is reported under reason `route-wraps-<sides>` (FB-HM-13; WARNING, lint-only). | WARNING | diagram-standards Edge Routing (shortest sensible route) / edge-hygiene 1.10.5 B3 |
| `structural-integrity` | An edge `source`/`target` id resolves to no placeable box (`edge-unresolved-source`/`-target`), or a node carries a non-positive-area geometry (`node-no-geometry`). A cross-check adapted from the awesome-copilot draw.io validator; unique-id and parent-chain checks are already enforced earlier (the single parser dedupes cell ids before geometry sees them; a parent cycle raises `parse-error`), so only the not-yet-covered checks are added here. | WARNING | R1 AC10 / awesome-copilot draw.io validator / edge-hygiene 1.10.5 B4 |
| `legend-boundary-coverage` | A Legend names a boundary that is **not drawn**: an `Outer boundary = …` line with no Boundary container on the canvas, or an `Inner boundary = …` line with no **nested** (network) boundary — the account-only context diagram that still lists an inner boundary (SEP 01/04, defect C10). The drawn boundaries are read **structurally** from the nesting of the parsed container boxes (`geometry.check_legend_boundary_coverage`), so the outer/inner check is provider-neutral and needs no mapping. **1.13.0 phase 3 item 17 (F5):** also flags a Legend line naming a **Region / Availability Zone / Subnet** which is not among the drawn container KINDS (08's "Account > Region > VPC" with no Region box). Precision-first: that half runs only when the caller classifies the drawn container kinds from the provider mapping (the same recognition `container-style` uses, via `classify_container_kinds`); a C4 / unrecognised-style diagram is judged on the outer/inner lines only. The mirror of `legend-present`: that checks the Legend exists; this checks it does not describe a boundary the reader cannot find. Reason `legend-names-undrawn-boundary`; offenders = the offending legend line(s). New in 1.10.12 (WS11), extended 1.13.0. | WARNING | diagram-standards Mandatory Legend Block / `legend_lines_for` |

### Rule Detail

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
- **`edge-label` (WARNING)** — Every edge must carry a non-empty, descriptive text
  label. An edge with a missing or empty label produces a WARNING. The finding
  names its offenders — the unlabelled edge cell ids (reason `empty-label:<n>`),
  so a materialised peering half-leg (`*-a` / `*-b`) with an empty label is
  reported by id (1.13.0 phase 3 item 17, F19). There is **no exemption** for a
  peering leg: the engine now labels both legs (the `-a` leg its marker, the
  `-b` leg the word `peering`, via `diagram_layout.peering_legs`), so a labelled
  leg passes and an empty one is a real defect.
- **`node-quote` (ERROR)** — Applies to **PlantUML/Mermaid identifier sources only**.
  A draw.io cell's `value` is a **display label** (free text rendered on the
  canvas), not an identifier; quoting it would render literal quotes, so a
  draw.io label is never flagged (draw.io is the only publishable source per
  D1). For a `.puml`/`.mmd` source, the allowed unquoted character set for a node name is
  `[A-Za-z0-9_-]`. A node name containing a space or any character outside that set
  must be enclosed in double quotes; an unquoted special-character node name is an
  ERROR.
- **`legend-present` (ERROR)** — Every diagram must include a Legend defining the
  standard line styles, colors, and change markers. A diagram with no Legend is an
  ERROR.
- **`companion-doc` (ERROR)** — Each `NN-topic.drawio` source must ship with its
  matching `NN-topic.diagram.md` Companion Document. A `.drawio` with no matching
  `.diagram.md` is an ERROR.
- **`frontmatter` (CRITICAL)** — Every Markdown document must begin with complete
  YAML Frontmatter. A missing required key, or a required key present with an empty
  value, is a CRITICAL finding.
- **`icon-resolved` (ERROR)** — Every diagram icon must be a resolved provider icon,
  not an unresolved placeholder. A placeholder icon is an ERROR.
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
- **`secret-safety` (CRITICAL)** — Snapshot files record non-secret metadata only.
  A Snapshot file that contains a secret value, key material, or a SecureString
  value is a CRITICAL finding.
- **`title-versioned` (WARNING)** — Every title cell must encode both a version
  identifier (`vN`) and an ISO 8601 date (`YYYY-MM-DD`). A title cell missing the
  version identifier or the date is a WARNING. **Design-time mode (1.21.0):**
  when the companion frontmatter sets `design_time: true`, the title may be
  `<provider> <workload> | <date> | vN` (the boundary / region part is optional and
  the region may contain spaces); the real-date and `vN` requirements are
  unchanged. Without the key the full format is required.
- **`mermaid-type` (WARNING)** — Mermaid is permitted only for sequence, flow, or
  state diagrams (and only for the render targets allowed by the diagram standards).
  Using Mermaid for any other diagram type is a WARNING.
- **`flow-legend` (WARNING)** — When a diagram labels its edges with numeric flow
  markers (`1`, `2`, `3`, …), it must include a `Flow` legend cell (first line
  exactly `Flow`) placed to the right of the diagram, with one `N. <description>`
  line per marker in ascending order. A diagram that uses numeric markers but omits
  the `Flow` legend, or whose `Flow` legend does not cover every marker, produces a
  WARNING. Diagrams that use descriptive prose labels instead of numeric markers are
  unaffected. **Implemented in v1.6.0.** This rule was specified from the first
  ruleset but had no implementation behind it — the generator always emitted the
  Flow cell, so every generated diagram happened to comply and the missing check
  went unnoticed. Only a hand-authored diagram could hit it, which is exactly the
  case a fresh install produces. A marker line may separate with `N.` or `N)`. An
  artifact whose Flow cell was not parsed (a programmatic `Artifact` with no
  `flow_legend_lines`) is **skipped**, not assumed to fail. **Companion steps
  (1.13.0).** When the Flow cell carries the `see companion` pointer a
  `flow_steps='document'` build draws, or the diagram has no Flow cell, the
  parser reads the numbered `N.` / `N)` lines of the companion
  `<name>.diagram.md` `## Flow` section (until the next heading), else a sibling
  `<name>.flow.md`, and records `flow_source` (`canvas` / `companion` /
  `missing`). Markers the companion leaves uncovered stay a WARNING naming
  them; markers whose steps are written nowhere (`flow_source=missing`) are an
  **ERROR** with reason `flow-steps-missing` (`reason_escalations`), offenders
  every marker. `flow-step-undrawn` judges the companion steps the same way.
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
- **`edge-approach` (WARNING)** — *Geometry-enforced.* An `orthogonalEdgeStyle`
  edge **never draws a diagonal**. When two consecutive points of a route are not
  axis-aligned, draw.io inserts its own corner and **chooses which way it turns**.
  So an unaligned pair in the source is not a diagonal on screen — it is a corner
  the author did not specify, and every other geometry check reads the points as
  given and therefore cannot see it. That is how an edge ends up grazing a glyph or
  sliding along a container border while every waypoint looked deliberate.
  Measured across the shipped corpus before v1.6.0, **30 routed edges** had such a
  leg: each router computed its corridor correctly but emitted the waypoint next to
  a contact from the *corridor's* coordinates rather than the *contact's*. Three
  conditions are reported:

  * `diagonal-leg` — two consecutive points are not axis-aligned.
  * `exit-leg-<axis>-want-<axis>` — the leg leaving the source does not meet the
    exit face head-on. A right/left face is met by a **horizontal** leg, a
    top/bottom face by a **vertical** one.
  * `entry-leg-<axis>-want-<axis>` — the same at the target. The canonical defect
    is a horizontal leg running **along** a node's top border into a top-centre
    entry, so the arrowhead slides across the glyph's edge instead of dropping
    into it.

  A **corner** contact lies on two faces and accepts either axis, so it is not
  constrained; an edge with no waypoints is a single straight run and is skipped;
  an edge that floats a contact is left to `edge-float`. Generated diagrams satisfy
  this by construction — the layout engine re-aligns after every repair and the
  shared builder aligns at render time — so the rule exists for hand-authored and
  hand-dragged sources. `scripts/orthogonalise_drawio.py` applies the same rewrite
  to a `.drawio` in place.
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
- **`edge-routing` (WARNING/ERROR)** — *Geometry-enforced from the parsed `.drawio` model.* The check is conservative to avoid false positives on validly routed diagrams. It flags: (a) a **non-orthogonal** edge; (b) a **waypoint-free** edge whose straight run between its real contact points passes through an unrelated node (`straight-through-<node>`); and (c) — **new in v1.5.1** — an edge whose **final approach leg reaches its own target's pinned entry contact from the wrong side**, so the leg pierces the target's glyph to reach the contact (`pierces-target-<node>`). Case (c) catches the canonical defect where an edge pins a *top* entry but its corridor sits *below* the icon, so the arrow enters up through the icon body instead of from above (or the mirror on any face). A waypointed edge is **not** blindly trusted: while its raw diagonal is not sampled (draw.io routes orthogonally, so the diagonal would false-flag a validly routed edge), its real **orthogonal knee** path — the horizontal-first axis-aligned segments draw.io actually draws between consecutive points — **is** sampled (case (d), **new in v1.5.4**), so a knee leg that slices an unrelated icon is flagged (`knee-through-<node>`). This closes the gap where a waypointed edge's L-shaped leg (the devoxx `e8` horizontal stub cutting the RDS glyph) stepped cleanly between diagonal samples yet rendered straight through the icon. The self-pierce criterion (c) is checked on every edge regardless of waypoints, because a wrong-side approach is a defect even when the rest of the route was deliberate. **Severity: an icon-crossing finding — `*-through-*` (b) or `pierces-target-*` (c) — is raised to ERROR on any class** (a line drawn over an icon it does not connect, or into its target from the wrong side, is a correctness failure, not a style nit); a bare non-orthogonal edge with no crossing stays a WARNING. Beyond the enforced core, edges should be orthogonally routed **Own-source self-pierce (1.13.0 phase 3, case (e)):** a waypointed edge whose first leg leaves a face-centre exit contact INTO its own source (a right exit whose first waypoint is left of the contact, a bottom exit heading up, and so on, beyond a 2px tolerance) runs back through the source glyph (SEP 08 IGW → EKS) and is reported as `pierces-source-<node>`, an ERROR on both classes like `pierces-target-*`. Corner contacts lie on two faces and are not judged.
  (`edgeStyle=orthogonalEdgeStyle` for `.drawio`), must not cross through a node icon,
  and must enter a node on its left/top and exit on its right/bottom. When one node
  side carries more than one edge, each edge uses a distinct contact point
  (`exitX/exitY`, `entryX/entryY`) so edges fan out rather than stack. Two edges must
  not share the same horizontal or vertical corridor: parallel runs are offset by at
  least one grid step (model `gridSize`, default `10`) using explicit waypoints, and an
  edge must not overlap an unrelated node, an edge label, or the right-side Flow/Legend
  blocks. When one node fans out to several targets on the same side, prefer a shared
  trunk just outside the node with branches leaving it in opposite directions over
  several near-parallel detours, and start arrow stubs just past the source perimeter
  (`exitPerimeter=0`) so they do not bite into the glyph. A violation of any of these is a
  WARNING.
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

- **`orphan-landscape` (ERROR)** — A `landscape`-class diagram must declare a
  `summary_of` cross-link (in its companion `.diagram.md` frontmatter) naming
  the sibling `flow` summary that overviews the same system. A landscape with an
  absent or empty `summary_of` is an ERROR. This encodes the "summary + detailed"
  pair as a checked contract: the ≤12-node `flow` summary carries the shape of
  the system, the `landscape` carries the full as-built, and neither ships
  orphaned. `flow` diagrams are unaffected.
- **`summary-of-unresolved` (WARNING)** — The `summary_of` value of a
  landscape is resolved against sibling files (same directory as the diagram):
  a bare stem, `<stem>.diagram.md` or `<stem>.drawio`. A value that names no
  such file, or a file in another folder, is a WARNING with reason
  `summary-of-unresolved:<value>`. It is advisory because `rule-engine-draw`
  writes `summary_of` for a landscape but does not yet write the paired
  summary itself (follow-up); generate the summary next to it to clear the
  warning.
- **`unknown-diagram-class` (WARNING)** — A companion `diagram_class` other
  than `flow`, `landscape`, `slide`, `topology` or `comparison` (for example a typo `landscap`) is read as `flow`;
  the rule reports the value instead of switching class silently.

- **`topology` / `comparison` classes and `panel-node-count` (1.20.0, opt-in)** —
  Both classes behave as `flow` for every rule except those named here: padding,
  direction and routing stay WARNING and no `summary_of` is required (`orphan-landscape`
  is landscape-only). `node-count`: `topology` is an ERROR above 24 nodes;
  `comparison` uses the landscape thresholds for the whole figure (WARNING above
  30, ERROR above 50). `panel-node-count` (WARNING, `comparison` only) holds each
  panel to 12 nodes and expects at least two populated panels. On a `comparison`
  `legend-placement` does not judge `left-of-diagram-body` (panels are separate
  pictures; an overlap is still reported); `graph-islands` is landscape-only, so
  it stays inert on both.
- **`slide-config` / `slide-width` / `slide-aspect` / `slide-min-pt` /
  `slide-caption-wrap` (WARNING, 1.20.0, opt-in)** — Scoped to
  `diagram_class: slide`; on every other class they are inert, so no existing
  diagram changes. The class behaves as `flow` everywhere else (12-node cap,
  WARNING-level padding, flow raster budget). The optional `slide:` block of the
  companion carries `figure_width_in` (printed width, inches), `min_pt`,
  `furniture_min_pt`, `aspect: [lo, hi]`, `max_model_width` and
  `title: metadata | visible`; unknown keys are reported by `slide-config`.
  The point size is measured from the file: `pt = fontSize * figure_width_in *
  72 / model_width` (`rule_engine.slide.pt_for`), with the model width taken
  from `content_bbox`. A `title: metadata` title cell is written with
  `visible="0"`: it is skipped by the geometry, `min-font-size` and the
  contrast / legend rules, while `title-versioned` still validates its text. On
  a `slide` the `legend-placement` reason `left-of-diagram-body` is not judged
  (Flow and Legend are pinned where the slide layout wants them); an overlap
  (`overlaps-node-*`, `overlaps-<container>`) still is. All five rules are
  WARNING for the first release of the class.

- **`exit-thirds` / `entry-thirds` identical contacts (1.13.0).** Two exits on
  one side (or two arrivals on one face) whose `(exitX, exitY)` /
  `(entryX, entryY)`, rounded to 3 decimals, are **identical** are reported first
  with reason `<side>-exits-identical(...)` / `<face>-entries-identical(...)`, an
  **ERROR on both classes** (`reason_escalations`). The landscape-only ERROR of
  `entry-thirds` already covered landscapes, so the identical escalation is
  class-independent rather than landscape-scoped (RuleSpec escalations cannot be
  scoped by class). A merely close pair stays `exits-merge` / `entries-merge`.
- **`exit-thirds` (WARNING/ERROR)** — *Geometry-enforced from the parsed `.drawio`
  model.* A node's service name renders under its icon, so edges fan out on the
  **right** side (see *Label-safe exits*). The rule enforces two soft, unambiguous
  conditions rather than a rigid grid: (1) a side carries **at most three** exits —
  a fourth means the node is over-connected, so split or re-lane; (2) any two exits
  on one side stay **distinct** (≥ ~⅕ of the side apart) so they do not merge into
  one doubled line at the glyph. It is deliberately *not* a `0.25/0.5/0.75` check,
  because the exit-priority ladder keeps a straight-line edge (a target directly
  opposite) on the centre while the others spread around it — more readable than
  forced thirds. The rule reads *exit* points only (source-side fan-out); a
  left-side exit is left to `edge-direction`, and edges that float their contact
  point are ignored. **Raised to ERROR** when two exits share the **exact same**
  contact point (identical `exitX` and `exitY` values) — this is a collision that
  always renders as overlapping lines, the canonical defect where two edges leave
  `exitX=0.5;exitY=1` and their stubs run along the same corridor. A near-miss
  (distinct but too close) stays a WARNING; an exact collision is an ERROR on both
  classes.
- **`entry-thirds` (WARNING/ERROR)** — *Geometry-enforced (new in v1.5.1).* The
  **entry-side mirror** of `exit-thirds`. `exit-thirds` inspects only *source*
  fan-out, so two edges arriving on the **same target face at the same contact
  point** were invisible to it — they render as a single doubled line into the
  glyph (the canonical defect: two `EC2 → RDS` edges both pinned at
  `entryX=0, entryY=0.5`). The rule groups every explicit entry point by
  `(target, face)` — a left entry (`entryX ≤ 0.5`) by its `entryY` band, a top
  entry (`entryY ≤ 0`) by its `entryX` band — and enforces the same two soft
  conditions: (1) a face carries **at most three** arrivals; (2) any two arrivals
  on one face stay **distinct** (≥ ~⅕ of the face apart). A right-edge entry
  already breaks the directional contract (`edge-direction` owns it) and floated
  entries are ignored. WARNING for `flow`; **raised to ERROR for `landscape`**,
  where a dense as-built must keep every arrival distinct — matching how the other
  routing-family rules (`edge-direction`, `edge-float`) escalate.
- **`overlay-legend-coverage` (WARNING)** — A diagram may carry an optional,
  double-encoded **overlay vocabulary** (shape + color + label) for findings and
  state — for example "spec-required-not-deployed" (red dashed box),
  "observability-overlay" (blue stroke), or change markers. When an overlay
  marker is used, the Legend must document it; an overlay marker not covered by
  the Legend is an **ERROR since 1.14.0** (was a WARNING). Diagrams that carry
  no overlay markers are unaffected.
- **`overlay-legend-coverage` display labels (1.19.0).** A marker whose cell carries `overlaylabel=<label>` (`build_diagram(overlay_labels=...)`, `Node.overlay_label`) is also covered when the label (4+ characters, case-folded) equals one whole Legend segment: the text between `=` / `:` delimiters, or the part of it before `(`, `;` or `,`. `overlay-rendered` accepts the same label form as the definition of a shaped term. The reason still names the machine token (`undocumented-overlay:<token>`). Without `overlaylabel` nothing changes.
- **`emphasis-legend-coverage` (WARNING, 1.20.0, opt-in)** — A node or container may carry `emphasis=muted` (`opacity=35`) or `emphasis=highlight` (a heavy ring or `strokeWidth=3`), written by `Node.emphasis` / `Boundary.emphasis`. The Legend must explain each term used: the token as a whole Legend token (`muted = dimmed, not active in this scenario`), or the `emphasislabel=<text>` display label (`build_diagram(emphasis_labels=...)`, the 1.19.0 overlay-label mechanism) as one whole segment of a Legend line. `container-style` ignores the emphasis tokens when it recognises a container: `opacity` and `emphasis` are not signature tokens, and a `highlight` box is matched without `strokeWidth`. A `kind=lane` / `kind=panel` container (`constants.NEUTRAL_CONTAINER_KINDS`) is a container that belongs to no provider: it is never judged by `container-style` and classifies to no kind.
- **`flow-steps-off-canvas` (WARNING, 1.20.0)** — `flow_steps='document'` draws a one-line pointer on the canvas and writes the numbered steps to the companion `## Flow` section. That is the sanctioned answer for a long list (diagram-standards → *Sectioned / paged Flow legend*), and `flow-legend` accepts it for every class. On a short `flow` diagram it hides the steps from the exported picture: a reader sees `Steps 1–6: see companion …` and no steps, and nothing reported it. The rule fires when the diagram class is `flow`, the steps came from the companion (a pointer cell, or no Flow cell at all) and there are at most 12 of them (a flow holds at most 12 nodes, so one path). Use `flow_steps="box"` (the default) or `"panel"` for such a figure, or keep `document` and accept the warning for a figure that is read next to its companion. A `landscape`, `topology`, `comparison` or `slide` diagram, a diagram that draws its Flow, and a list over 12 steps are unaffected. offenders = none; reason `flow-steps-off-canvas:<n>`.
- **`overlay-rendered` (ERROR)** — *New in 1.14.0 (RE-FB-001).* The mirror of
  `overlay-legend-coverage`. Before 1.14.0 the `spec-required-not-deployed`
  term had no shape entry, so `build_diagram` drew no ring for it while the
  Legend still read `Dashed red = spec-required-not-deployed`; a missing
  guardrail looked like a deployed service and every gate passed. The engine now
  draws a red (`#D64550`) dashed ring for `spec-required-not-deployed` and a blue
  (`#0062AD`) solid ring for `observability-overlay`, both 2.5pt and always
  double-encoded with a standard Legend line. The rule reports a Legend that
  defines a shaped term no cell carries (`legend-overlay-not-drawn`) and a
  marked node with no `overlayring-<id>` cell (`overlay-not-rendered`).
- **`indistinguishable-role-glyphs` (WARNING)** — *New in 1.14.0 (RE-FB-002).*
  AWS pack 07312026 ships no Guardrails or Knowledge Bases glyph, so
  `bedrock_guardrails` and `bedrock_kb` draw the base Bedrock icon, and
  AgentCore's own icon is near-identical at 48px. A mapping entry may declare
  `glyph_family` (glyphs that read as one) and `badge` (a short tag such as
  `GR` / `KB`). When two roles of one family share a canvas, `build_diagram`
  emits `role=<name>` on each and draws the badge (`rolebadge-<id>`, an opaque
  white tag in the icon's top-right corner, bold 12px). The rule reports a
  family where two or more roles are still unbadged.
- **`container-overlap` (WARNING/ERROR)** — *Geometry-enforced from the parsed
  `.drawio` model.* Two boundary containers may **nest** (Account ⊃ Region ⊃
  Availability Zone) but two **sibling** boundaries — neither containing the
  other — must not overlap. Overlapping peer boundaries put shared canvas area
  under two labelled groups at once, so a node in that area is ambiguous about
  which boundary owns it (the primary-VPC box bleeding into the passive-VPC box
  is the canonical defect). WARNING for `flow`; **ERROR for `landscape`**, where
  the nested boundary hierarchy is the primary device that keeps a large
  as-built legible.
- **`access-aggregation` (WARNING/ERROR)** — An access diagram's job is to
  collapse a large account into a small `principal → policy → resource` graph.
  When the drawn node count exceeds the access profile's `node_cap` (default
  12), the diagram is an exploded mesh rather than an aggregated view. Only an
  access diagram (companion `diagram_type` resolving to `lint_profile: access`)
  is evaluated; every other diagram is unaffected. WARNING for `flow`; **ERROR
  for `landscape`**, where an un-aggregated as-built access view is a harder
  failure. New in 1.11.0 (WS7).
- **`data-classification` (WARNING/ERROR)** — A data-flow audit must state, for
  every store of regulated data, how it is classified. The rule fires when a
  dataflow diagram (companion `diagram_type` resolving to `lint_profile:
  dataflow`) names a data store flagged as PII (`pii` / `personal` / `gdpr` / …)
  with no classification marker (`encrypted` / `classified` / `tokenized` / …).
  Only a dataflow diagram is evaluated; every other diagram is unaffected.
  WARNING for `flow`; **ERROR for `landscape`**, where an unclassified PII store
  on the audit as-built is a harder failure. New in 1.11.0 (WS8).
- **`edge-direction` (WARNING/ERROR)** — *Geometry-enforced.* The **directional
  contract**: every edge that declares explicit contact points must **exit** its
  source on the **right or bottom** face and **enter** its target on the **left or
  top** face. Edges that float their connection (no explicit contact point) are
  left to the perimeter router and not judged (`edge-float` owns them). WARNING
  for `flow`; **ERROR for `landscape`**.

  **Face classification (v1.6.0).** The check reads which *face* of the unit
  square each contact point lies on, not which half-plane it leans into. The
  pre-1.6.0 logic tested `exitX >= 0.5` in order to admit the right edge **and**
  the top-right / bottom-right corners — but `exitX >= 0.5` is also true of
  `(0.5, 0)`, the **top-centre** point, so a pinned top exit was "rescued" by its
  own x and an edge leaving straight out of the top of its glyph linted clean.
  That is precisely what a clean-room install produced: an `EC2 → S3` edge pinned
  `exit=(0.5, 0)`, visibly rising out of the top of the EC2 icon, with no finding.
  The entry side had the mirror hole — a bottom-centre arrival `(0.5, 1)` was
  rescued by `entryX <= 0.5`. So:

  * a valid **exit** lies on the **right** (`exitX >= 1`) or **bottom**
    (`exitY >= 1`) face. The top-right `(1, 0)` and bottom-right `(1, 1)` corners
    stay legal because they lie on the right face too; the top-centre `(0.5, 0)`
    and left-centre `(0, 0.5)` points are defects.
  * a valid **entry** lies on the **left** (`entryX <= 0`) or **top**
    (`entryY <= 0`) face. The bottom-left `(0, 1)` corner stays legal; the
    bottom-centre `(0.5, 1)` and right-centre `(1, 0.5)` points are defects.
  * a *band* pin that names no face (e.g. `exitX=0.75` with no `exitY`) keeps the
    pre-1.6.0 lean test, so every prior judgement on a single-axis pin is
    preserved.

  The reason names the offending face — `exit-top-not-right-or-bottom`,
  `exit-left-not-right-or-bottom`, `enter-bottom-not-left-or-top`,
  `enter-right-not-left-or-top` — so the author knows which contact to move.

  **Back-edge-to-external-actor escape (guidance, Theme 11).** The directional
  contract wants a leftward back-edge to exit the source's right and loop (the
  documented exit-right / loop / enter-left pattern). But a grade-callback /
  response back-edge from a boundary-internal node to an **external actor** that
  sits to the LEFT and whose only crossing-free route is blocked by a node
  **directly below the source** has no contract-legal right/bottom exit left: the
  bottom is occupied and the right loops back across the whole diagram. The honest
  route is a **left-face exit**, which trips `edge-direction` with no exemption.
  Treat this as the actor-facing sibling of the existing below-left back-edge
  rule: when the only crossing-free exit for a back-edge **to an external actor
  outside the boundary** is blocked by a node directly below the source, the
  left-face exit is the sanctioned route and the resulting WARNING is accepted,
  not re-routed into a worse crossing. (Guidance only — no change to the
  `edge-direction` condition or severity.)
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
- **`companion-elements` (WARNING)** — *New in 1.15.0.* The companion is the prose a reader gets with the picture, so what the picture shows must be named in it. Both sides are compared on **normalised text**: casefolded, every run of non-alphanumerics collapsed to one space, matched on whole words (`API Gateway` matches `api-gateway`, not `apigateway`). **A node label appears** when its normalised text, or that of any one line of a multi-line label, or the label without a trailing `-standby`, is a substring of the normalised companion body (frontmatter excluded; headings, tables and code are part of the body). **A Flow step appears** when its number is cited in the companion prose (`marker 7`, `step 3`, `(5)`, as `companion-marker-ref` reads them, plus a range such as `markers 1-9`) or its description text is quoted. Steps are judged only for a diagram whose companion cites at least one marker, and never when the steps themselves live in the companion (`flow_steps='document'`), and only the steps an edge marker draws. Conservative by design: `landscape` diagrams are skipped (the companion summarises 30-50 nodes, it does not enumerate them), a label with no alphanumerics is skipped, and a bare numbered list is not taken as a step list. A diagram whose node labels are cell ids (`lb-primary`) is flagged until the companion names them: the finding is correct, name them in the prose.
- **`node-naming` (WARNING)** — *New in 1.15.0; definitions in `rule_engine/naming.py`.* **Duplicates:** the label is normalised (casefolded, whitespace collapsed, a hyphen soft-wrap rejoined, a trailing `-standby` removed); two nodes with one key under the **same parent container** are reported. The same label under different containers is a legitimate mirror (primary and passive region) and is not. **Mixed casing:** a label has a style only when it is `kebab-case`, `snake_case`, `camelCase` (one token), or several words starting upper-case (`Title Case`, which includes acronyms such as `API Gateway`) or lower-case (`lower case`). A single plain word (`Lambda`, `RDS`) has none, since one word cannot tell the styles apart. With two or more styles present, the nodes outside the most frequent style (ties: the style that sorts first) are the offenders. No acronym allow-list is needed, so none is shipped. Over the shipped examples it reports 0 duplicates and no mixed casing; the 11 findings are in SEP test fixtures that mix `Title Case` service names with kebab-case resource names.
- **`colour-blind` (WARNING)** — *New in 1.16.0; `rule_engine/cvd.py`.* Colours are grouped per `strokeColor` (an edge without one is black; `none` and unresolvable colours are skipped). A pair of groups is flagged when it is distinct to normal vision and merges under at least one simulated deficiency, unless the two groups have no channel signature in common: dashed or solid, `dashPattern`, `strokeWidth`, `startArrow` / `endArrow`, and a non-numeric label (a numbered flow marker is not a channel, every edge has its own). The Legend is text and names colours in words, so it is judged through the cells it describes, not on its own. Offenders are the cell ids of both groups, sorted.
- **`edge-protocol` (WARNING)** — *New in 1.16.0; `rule_engine/edge_metrics.py`.* A node endpoint is inside a container when its box is inside the container box (the test `edge-escapes-container` uses); an edge crosses a boundary when its two endpoints are inside different sets of containers. A protocol is a case-insensitive word match from a fixed list (`PROTOCOLS`) in the edge label, or, for a numeric marker, in the matching Flow step (canvas or companion). Limit: a service name that is also a protocol word (`Azure SQL`) counts as a match.
- **`edge-bends` / `back-edges` (WARNING)** — *New in 1.16.0; `rule_engine/edge_metrics.py`.* Bends are direction changes along the route (contact, waypoints, contact), repeats and collinear runs ignored. Thresholds are calibrated on `examples/**`: bend counts over 168 routed edges are 0:39, 1:9, 2:16, 3:88, 4:48; the back-edge share peaks at 4/21 (a landscape) and 2/7 (a summary).
- **`stale-diagram` (WARNING)** — *New in 1.16.0.* `next_review_date` is a required companion key already (`kb-frontmatter.md`); the rule compares it, as an ISO date, with `Artifact.today`. `rule-engine-lint --today YYYY-MM-DD` sets it; without the flag the CLI passes today's local date. The rule itself never reads the clock, so a test or a golden passes a fixed date.
- **`corridor-sharing` (WARNING)** — *Geometry-enforced.* Two **unrelated** long
  edges must not run in the same straight corridor: a pair whose dominant
  horizontal (or vertical) segment lies on the **same grid line** with overlapping
  extent is flagged, because the two lines merge into one and cannot be told apart.
  A **shared trunk is exempt** (diagram-standards "shared trunk, opposite
  branches"): two edges that leave the *same source* or reach the *same target*
  may share their stub before branching. Only long runs (> two grid steps) count;
  short adjacent stubs are ignored.
- **`edge-float` (WARNING/ERROR)** — *Geometry-enforced.* Every edge must fix its
  contact points (`exitX/exitY` + `entryX/entryY`) so the directional contract is
  checkable and the perimeter router cannot drift a side. An edge that sets
  **neither** an exit nor an entry point floats its connection. WARNING for `flow`;
  **ERROR for `landscape`**, where a dense diagram must pin every contact side.
- **`edge-crosses-label` (WARNING)** — *Geometry-enforced.* A node's service name
  renders in a caption band **below** its icon (`verticalLabelPosition=bottom`).
  A horizontal corridor placed one grid step under an icon runs straight through
  that caption even though it clears the icon box. This samples each edge's full
  polyline (its real contact points plus every `<mxPoint>` waypoint) against every
  **unrelated** node's label-band rectangle (icon bottom … +one label line) with
  the same `segment_crosses_box` predicate the routers and `edge-routing` use, so
  a run cutting through a service name is flagged even when the icon-box rules
  pass. The router avoids it by insetting every horizontal corridor past the
  source (or upper) row's label band; a hand-authored edge that ignores the band
  trips the rule. **Caption width (1.10.7):** the band is as wide as the caption
  TEXT, not the 78px icon — longest line × 7.0px/char (the same conservative
  12px estimator the container-caption checks use), centred on the icon and never
  narrower than it, 16px per line when it wraps past one line. A wide caption
  ("partner-central-sync") overhangs its icon on both sides, and an edge through
  that overhang reads as striking the name out. **The edge's own source/target
  caption is no longer silently exempt (1.10.12, WS2):** a bottom drop that
  strikes the name under its *own* icon is reported under the distinct reason
  **`edge-crosses-own-label`** (an unrelated-caption crossing keeps the reason
  `crosses-label-band`). The engine's WS2 caption-safe pass removes the cut wherever
  a legal side corridor exists — spine edges from a captioned source take the
  Variant A side corridor (see diagram-standards → *Vertical spine vs straight
  bottom drop*), and the remaining masked cases draw the edge beneath the vertex
  so the opaque caption background hides the line. It does not reach zero
  everywhere: after 1.13.0 the 17 shipped goldens carry 5 own-caption cuts (on
  overloaded faces) and the SEP regression fixtures carry 0-5 each, mostly on
  hand-pinned edges (REVIEW.md G15 lists the measured numbers). A hand-authored bottom drop through the
  source's own name trips `edge-crosses-own-label`. The layout engine's scored
  objective keeps the icon-width band, so engine output is unchanged. Advisory
  (WARNING) for both classes.
- **`marker-label-collision` (WARNING)** — *New in 1.10.7. Geometry-enforced.* A
  numbered flow-marker renders at its anchor (`marker_anchor`: the signed
  arc-length position along the route). When that anchor falls inside any node's
  caption rectangle — the caption-width box described under `edge-crosses-label`,
  inclusive with a half-pixel tolerance — the number overprints the service name
  (the quick summary's `4` printed across `alerts`). Every node is checked, the
  edge's own endpoints included. offenders = the marker edge and the node; reason
  `marker-on-caption`. **A second reason `marker-on-icon` (1.10.12, WS7):** when
  the anchor instead falls inside a node's 78×78 **icon** box, the number
  overprints the glyph; `check_marker_icon_collision` reports it alongside the
  caption case. Lint-only (the engine's scored objective does not read it).
  **1.11.0 ITEM C (audit E-08):** raised to **ERROR** on a network / component /
  flow diagram — the kinds a reviewer reads a numbered flow off, where a number
  smeared across a service name is a correctness failure — and **WARNING** on a
  landscape inventory / other classes (the `_is_network_component_or_flow`
  predicate: `component` is recognised by its `diagram_type`, since it is NOT in
  `_C4_DIAGRAM_TYPES` nor a network type). The engine-side companions are the
  near-source long-edge default anchor (`geometry.marker_anchor` /
  `LONG_EDGE_MARKER_LEN`) and the extended `resolve_marker_collisions` phases
  2–3, which seed from that near-source anchor and slide a badge off a caption /
  icon / border before the escalated finding can fire on a clean corpus.
- **Marker border clearance (1.13.0).** `marker-on-container-border` and
  `marker-on-group-border` use `MARKER_BORDER_CLEARANCE` = `MARKER_BADGE_RADIUS`
  (10px) + 6px = **16px**, strict: a badge one grid step from a frame still
  touched it. The engine's marker slide (`resolve_marker_collisions` phase 3)
  uses the same constant, so engine output clears it.
- **`marker-on-container-border` (WARNING/ERROR)** — *New in FEAT-001. Geometry-enforced.* The container-border sibling of `marker-label-collision` (a numbered flow-marker on a node caption) and `marker-on-icon` (a marker on a node glyph), modelled on `edge-on-container-border` — but it is the marker's rendered **anchor** point, not a long edge leg, that sits on the border. A marker whose anchor (`marker_anchors`) lies within one grid step (`MARKER_EDGE_CLEARANCE` = 10px, with `AXIS_EPS` tolerance) of a Boundary container's left / right / top / bottom edge overprints the account / VPC frame — the defect the 01 / 01b review surfaced, marker `9` smeared on the SEP account box border. A vertical border (left / right) is judged only when the anchor's y lies within the border's y-extent; a horizontal border (top / bottom) only when the anchor's x lies within its x-extent, so a marker beside but off the end of a border is not flagged. Every container is checked; reason `marker-on-border`, offenders = the marker edge and the `<container>.<side>`. Lint-only — **not** part of `rule_violations` (the solver oracle), like the other `marker-*` rules. **1.11.0 ITEM C (audit E-08):** raised to **ERROR** on a network / component / flow diagram (`_is_network_component_or_flow`), **WARNING** on a landscape inventory / other classes. The engine-side companions are the near-source long-edge default anchor (`geometry.marker_anchor` / `LONG_EDGE_MARKER_LEN`) and the extended `resolve_marker_collisions` phases 2–3, which seed from that near-source anchor and slide a border-overlapping badge into open space.
- **`marker-on-container-caption` (WARNING/ERROR)** — *New in 1.13.0 phase 3 item 16. Geometry-enforced.* The caption sibling of `marker-on-container-border` (a marker on a box border), `marker-label-collision` (a marker on a node caption) and `marker-on-icon` (a marker on a node glyph). A numbered flow-marker whose rendered anchor (`marker_anchors`) falls inside a Boundary container's left-aligned caption text box — as wide as the caption TEXT (`container_caption_geom`, inclusive with `AXIS_EPS`) — prints the step number across the account / VPC / subnet name (the 10 feedback: marker 4 on the `private-app 1a` caption, marker 9 on the Atlas peer caption). Every container is checked; reason `marker-on-container-caption`, offenders = the marker edge and the container id. Lint-only — **not** part of `rule_violations` (the solver oracle), like the other `marker-*` rules. Raised to **ERROR** on a network / component / flow diagram (`_is_network_component_or_flow`), **WARNING** on a landscape inventory / other classes. The engine remedies it before the rule fires: `resolve_marker_collisions` gains a **phase 4** that slides a caption-overlapping marker along its own edge to a clear spot, and phases 2–3 never slide a marker ONTO a container caption (the caption boxes join the slide's obstacle set).
- **`marker-collision` (WARNING)** — *Geometry-enforced (1.10.5; foreign-edge
  reason 1.10.7).* Two reasons. `markers-overprint`: two markers render closer
  than `MARKER_MIN_SEP` (24px) and read as one number. `marker-on-edge-<id>`: a
  marker's anchor lies closer than `MARKER_EDGE_CLEARANCE` (10px, strict) to a
  segment of a **different** edge, so that edge's line strikes the number (the
  quick summary's `9` run printed through marker `8`). The second threshold is
  one grid step, not `MARKER_MIN_SEP`: it measures marker-to-line, half of one
  12px glyph, and the sanctioned one-grid-step parallel corridor puts a
  neighbour's line exactly 10px from a marker, which must not be flagged. The
  shared builder (`build_diagram`) and `edge_hygiene_text` slide such a marker
  along its **own** edge to a clear spot (`resolve_marker_collisions` phase 2);
  a marker with no clear spot is left in place and reported here. offenders =
  the marker edges, then the foreign edges. Corpus: 0 findings; the quick
  1.10.0 summary fixture: 1. WARNING on both classes.
- **`edge-crossing-excess` (WARNING/ERROR)** — *Geometry-enforced (1.10.5; hard
  cap 1.10.7).* Counts edge–edge crossings with the same detection `route_cost`
  minimises, against `E` routable edges. More than `ceil(0.25 × E)` is a WARNING
  on both classes (`crossings-over-cap:X/E`). On a **`landscape`**, more than
  `0.5 × E` (`HARD_CROSSING_RATIO`) is an **ERROR** (`crossings-over-hard-cap:X/E`):
  calibrated across the corpus, the densest shipped diagram crosses 0.22 × E and
  the HA landscapes 0.14 × E, while the 1.10.0 quick landscape crossed 28 times on
  28 edges (1.00 × E). A `flow` diagram stays WARNING-only — its ≤ 12-node cap
  already bounds the damage.
- **`edge-crossing-avoidable` (WARNING)** — *New in 1.10.12 (WS3, C7).
  Geometry-enforced.* The directional contract leaves an edge up to four legal
  face pairs (exit right/bottom × entry left/top); choosing among them by a
  geometric precondition instead of by crossings left crossings a different
  legal face would remove (SEP 09 `e3`: a back-edge entering CloudFront's
  LEFT face, where `e1` already arrived, when its TOP face was legal, shorter
  and crossing-free). The rule greedily re-routes one edge of a crossing pair
  at a time onto another legal face pair — a stub out of the exit face, one
  lane, a stub into the entry face, entry slots kept distinct from the face's
  other contacts — and counts the crossings such swaps remove. A swap counts
  only when it lowers the total crossing count AND adds nothing: no icon,
  node caption, text box, foreign container or container caption crossed, no
  shared corridor or border ride, no detour hook, and no routing finding the
  oracle did not already report. A bottom exit is offered only from a source
  with no caption below its icon (Variant A). Each edge swaps at most once.
  Reason `avoidable:<removed>/<crossings>`; offenders = the swapped edges.
  The engine runs the same test as its final crossing-repair pass
  (`crossing_repair.plan_crossing_repair`, after the caption-safe pass in
  `build_diagram`), so engine output never trips it; it is published so a
  hand-authored diagram is held to the same standard. Advisory (WARNING) on
  both classes; `edge-crossing-excess` still caps the total.
- **`collinear-edges` kinds (1.13.0).** `geometry.collinear_edge_findings`
  classifies each pair: `end-to-end-merge` (no shared endpoint, legs not
  overlapping, facing ends within `COLLINEAR_GAP` — the two lines read as one
  continuous edge between unrelated nodes; **ERROR on `landscape`**, carried on
  the hit's own severity), `pass-through-illusion` (an in-edge and an out-edge
  of one node meeting at a shared point on one line; before 1.13.0 exempt as a
  "trunk junction" — the exemption now needs both edges to leave, or both to
  enter, the shared node), `collinear` (the rest). One kind per pair, the most
  severe. **1.14.0 (RE-FB-003):** `cross-source-overlap` — legs of two edges
  that share NO endpoint node overlapping by at least 10px
  (`geometry.CROSS_SOURCE_OVERLAP_MIN`) — is an **ERROR on both classes**: the
  FIUB 02 landscape's `slack → alb_ai` and `devhooks → waf` shared x=140, so
  the reader could not tell which actor fed the ALB. A fan-out / fan-in (shared
  source or target) keeps its exemption or WARNING. The engine's collinear-shift
  pass now also tries each candidate with its first / last corridor lane moved
  by one or two grid steps, and may trade one extra crossing for each
  cross-source pair it removes, never past the landscape hard cap (0.5 x E).
- **`collinear-edges` (WARNING)** — *New in 1.10.12 (WS8, C5).
  Geometry-enforced.* Two **unrelated** edges whose parallel legs sit on (or
  within two grid steps of) the same grid line with overlapping extents read
  as **one line**: the viewer cannot tell there are two flows (SEP 03 `e2` +
  `e11` at model y=127; SEP 08 `e4` / `e5` / `e10` at y=789). The rule is pure
  geometry (`geometry.collinear_edge_pairs`): a leg is counted only when it is
  at least two grid steps long, the two legs are under two grid steps apart,
  and their extents overlap or leave a gap of at most `COLLINEAR_GAP` along the
  line. Two legs meeting at a shared point of edges that share an endpoint node
  (a sanctioned trunk junction) are exempt, and so is a gap a node icon
  visibly terminates (a chain running straight through a node). Reason
  `collinear:<pairs>`; offenders = the two edge ids of each pair. The engine's
  collinear-shift pass (`collinear_repair.plan_collinear_shift`, after the
  crossing-repair pass in `build_diagram`) re-routes one edge of each pair onto
  another legal route — keeping the move only when the pair count drops and no
  other finding (crossing, back-edge, caption strike, …) is added — so engine
  output never trips it; it is published so a hand-authored diagram is held to
  the same standard. Advisory (WARNING) on both classes.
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
- **`flow-step-undrawn` (WARNING)** — *New in 1.10.12 (WS5, C2).* `flow-legend`
  checks that every edge marker has a Flow line; nothing checked the other
  direction, so a step whose edge was folded into the legend (the 1.10.11
  edge-folding lever) linted clean while its node lost its only relationship:
  SEP 05 step 7, 06 steps 7/10/11 (Bedrock orphaned), 07 steps 8/9 (the
  processor orphaned), 09 step 17. The rule reads the parsed `Flow` cell and
  the edge labels (a single marker `7` or a list `7, 8`); a step line that says
  `(not drawn)` is a declared context-only step and is exempt. Section
  headers (`Ingest (1-4)`) are not steps. WARNING on both classes; the engine's
  return bus (diagram-standards → *Return flows ride the return bus*) is the
  sanctioned alternative to folding a reply.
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
- **`arrow-style` (WARNING)** — *Geometry-enforced.* Prefer an **open** arrowhead
  (`endArrow=open;endFill=0`) over a heavy filled head, and keep stroke width at ≥ 1pt.
  An edge with a filled head (`block`/`classic`/`diamond`/`oval`, fill on), an unspecified
  head (which defaults to filled `classic`), or a sub-1pt `strokeWidth` produces a WARNING.
- **`edge-bidirectional` (WARNING)** — *New in 1.10.0. Geometry-enforced.* A
  two-way relationship drawn as one **double-headed** arrow hides which side
  depends on which; the provider guidance (AWS `diagram-as-code`) is to draw
  **two single-ended edges** (preferred) or annotate one edge with
  request/response. An edge trips this when its style sets **both** a
  non-`none` `startArrow` and a non-`none` `endArrow`. Arrow-token defaults are
  resolved as draw.io does: an unspecified `startArrow` is `none`, so the common
  single-head edge is never flagged; the rule fires only when the author has
  explicitly placed a head on the start too (and has not turned the end head
  off). WARNING on both classes.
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
- **`parse-error` (ERROR)** — *New in 1.7.0.* The Linter parses every `.drawio`
  with an XML parser (`rule_engine.drawio_model`), not with regexes, so a "clean"
  result means a clean diagram rather than an unparsed file. When a file does not
  parse as XML, a Compressed_Page cannot be decompressed, geometry construction
  raises, or the document declares a DTD or an entity (the billion-laughs class),
  the artifact carries a `parse-error` **Blocking** finding that names the file
  and the machine-readable cause (`dtd-or-entity-declaration`, `geometry:<Type>:<msg>`,
  `parent-cycle:<id>`, …). Because there is no model to evaluate, **every other
  rule is skipped for that artifact** — the Linter checks `parse-error` first and
  short-circuits, so an unparsed file is blocked rather than silently passing the
  geometry rules (R1.8, R1.9).
- **`edge-endpoint` (WARNING/ERROR)** — *New in 1.7.0.* An edge whose `source`
  or `target` references a non-existent cell, or that has neither, is reported
  with the offending endpoint (`missing-source`, `missing-target`,
  `dangling-source:<id>`, `dangling-target:<id>`). A detached endpoint renders as
  a line to nowhere; the CLI records one status per edge from the parsed model.
  WARNING for `flow`; **raised to ERROR for `landscape`**, where a dense as-built
  must resolve every endpoint (R1.10).
- **`source-format` (ERROR)** — *New in 1.7.0.* draw.io is the only publishable
  diagram source (decision D1): every architecture diagram in the corpus and the
  mandatory triple are draw.io. A diagram authored in a non-canonical source
  (`.puml` / `.mmd`) is discovered by `--all` as a diagram Artifact with its
  `source_format` set and blocked with a `source-format` ERROR, so a PlantUML or
  Mermaid file is not published as-is but converted to a `.drawio` triple (R10.3).

## Diagram Class (flow vs landscape)

Every diagram has a **class** that selects which node-count and container rules
apply. The class is declared in the companion `.diagram.md` frontmatter key
`diagram_class` and defaults to `flow` when absent, so every pre-1.3.0 artifact
keeps its exact behavior.

| Rule | `flow` (default) | `landscape` (as-built / inventory) |
| --- | --- | --- |
| `node-count` | ERROR at &gt; 12 | WARNING at &gt; 30, ERROR at &gt; 50 |
| `container-padding` | WARNING | **ERROR** (containers are load-bearing) |
| `container-overlap` | WARNING | **ERROR** (sibling boundaries must not overlap) |
| `edge-direction` | WARNING | **ERROR** (directional contract is strict) |
| `edge-float` | WARNING | **ERROR** (every edge must pin its contact points) |
| `entry-thirds` | WARNING | **ERROR** (arrivals on one face must stay distinct) |
| `collinear-edges` | WARNING; **ERROR** for `cross-source-overlap` (1.14.0) | WARNING; **ERROR** for `end-to-end-merge` and `cross-source-overlap` |
| `edge-endpoint` | WARNING | **ERROR** (a dense as-built must resolve every endpoint) |
| `access-aggregation` | WARNING | **ERROR** (an un-aggregated as-built access view is a harder failure) |
| `data-classification` | WARNING | **ERROR** (an unclassified PII store on a dataflow as-built is a harder failure) |
| `edge-crossing-excess` | WARNING (> ⌈0.25×E⌉) | WARNING (> ⌈0.25×E⌉), **ERROR** (> 0.5×E) |
| `edge-routing` (icon crossing) | **ERROR** | **ERROR** (a run through an icon it does not connect / into its target from the wrong side) |
| `geometric-containment` | WARNING | **ERROR** (a hidden non-membership is a correctness failure; also ERROR on a network diagram) |
| `scope-placement` | WARNING | **ERROR** (a node in a boundary stricter than its effective scope; also ERROR on a network diagram) |
| `supporting-data-edges` | WARNING | **ERROR** (a fabricated chain through an ops node is a correctness failure) |
| `orphan-landscape` | n/a | ERROR unless `summary_of` names a `flow` summary |
| `node-connectivity` | WARNING | WARNING (an overlay marker is the sanctioned exemption) |
| `graph-islands` | n/a | WARNING (the connected nodes form one graph; `supporting` / `standby` nodes left out) |
| `legend-placement` | WARNING; **ERROR** for `overlaps-node-*` | WARNING; **ERROR** for `overlaps-node-*` |
| `container-caption-overflow` | WARNING; **ERROR** for `caption-overprints-node` | WARNING; **ERROR** for `caption-overprints-node` |
| numbered flow markers | expected | optional (a landscape has no single path) |
| typed classes (topology, comparison) | as `flow`, node cap 24 / panels | n/a (not a landscape; no `summary_of` needed) |
| `slide-*` rules | inert | inert (they apply only to `diagram_class: slide`, which is `flow` for every other rule) |
| `overlay-legend-coverage` | **ERROR** when an overlay marker is undocumented (1.14.0) | **ERROR** when an overlay marker is undocumented (1.14.0) |
| `overlay-rendered` | **ERROR** (1.14.0) | **ERROR** (1.14.0) |
| raster budget (export guidance) | ≤ 1600px / < 500KB | ≤ 3600px / < 2MB (a wide as-built stays legible) |

Rules:

- A **`flow`** diagram is a narrative / data-flow view. It keeps the 12-node cap
  and the numbered-flow-marker convention. This is the default and the only
  class a diagram has unless its companion declares otherwise.
- A **`landscape`** diagram is a system-of-record / as-built inventory view. Its
  value is completeness on one canvas, so the node cap is relaxed (WARNING &gt; 30,
  ERROR &gt; 50) while other rules tighten: containers become mandatory and their
  padding is an ERROR, and the diagram must cross-link to a `flow` summary.
- **Sanctioned pair.** A `landscape` declares `summary_of: <flow-diagram>` and
  the paired `flow` summary may declare `detailed_view: <landscape-diagram>`.
  The pair is one publishable unit: the ≤12-node summary carries the shape, the
  landscape carries the full as-built. A `landscape` with no `summary_of` is an
  `orphan-landscape` ERROR.
- **Overlay vocabulary (optional, both classes).** A diagram may double-encode
  findings/state as shape + color + label (e.g. red dashed box =
  "spec-required-not-deployed", blue stroke = "observability-overlay", change
  markers 🆕/🔄). When used, every overlay term must be documented in the Legend
  (`overlay-legend-coverage`).

## Publication Eligibility

The Linter reports publication eligibility for each evaluated artifact using this
rule:

- An artifact is **eligible for publication** if and only if it has **zero CRITICAL
  findings and zero ERROR findings** (Requirement 7 AC2). WARNING findings do not
  block publication.
- An artifact with **at least one CRITICAL finding or at least one ERROR finding**
  is **blocked from publication** (Requirement 7 AC3).

Interface shape:

```
lint(artifact) -> {
  findings: [ { rule, severity } ],
  eligible_for_publication: bool   # true iff zero CRITICAL and zero ERROR findings
}
```

## Ruleset-Unavailable Behavior

This file is the authoritative ruleset. If this file (`diagram-lint.md`) is
**missing or cannot be read**, the Linter SHALL:

1. Return a **`ruleset-unavailable`** error, and
2. Report **every** evaluated diagram and document as **blocked from publication**
   (Requirement 7 AC14).

No artifact is ever eligible for publication while the ruleset is unavailable.
