---
inclusion: auto
name: diagram-standards-content
description: Diagram standards part 2 covers grouping strategies, inventory completeness, overlay vocabulary, node quoting, edge labels, numbered flow legend. Load when labelling, grouping or marking findings.
---

# Diagram Standards: Grouping, Inventory, Overlays, Labels and Flow Legend

Part of the diagram standards; the index and the Quick Checklist are in `diagram-standards.md`.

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
