---
inclusion: auto
name: diagram-standards-layout
description: Diagram standards part 4 covers directional convention, named routing patterns, container padding and nesting, canvas quality, external actors. Load when placing containers or fixing edge exits.
---

# Diagram Standards: Edge Routing Conventions, Containers and Canvas

Part of the diagram standards; the index and the Quick Checklist are in `diagram-standards.md`.

Continues the `## Edge Routing` section of `diagram-standards-routing.md` (the first line below is its next paragraph).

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

**Furniture skin (default `soft`).** The Flow/Legend box colours are `Skin` style channels, never geometry: `furniture_stroke` (`none` default, `black`, `light` or a hex), `furniture_fill` (`#RGB`/`#RRGGBB`, default `#F2F3F3`) and `furniture_font_color` (hex or `None` for no `fontColor` token, default `#232F3E`, about 11.5:1, above the 4.5:1 floor). A bad colour is a `SpecError`. The default is the `soft` look: borderless boxes. `Skin.preset("classic")` gives the old look (black border, white fill) byte for byte, and explicit `Skin(...)` arguments win over the defaults. Box heights are unchanged. A box with `strokeColor=none` has no visible frame, so `text-padding` skips it by design; the spacing tokens are still emitted.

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
