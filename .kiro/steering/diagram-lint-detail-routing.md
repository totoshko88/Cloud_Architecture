---
inclusion: auto
name: diagram-lint-detail-routing
description: Detail for edge routing, contact, corridor, collinear, crossing and flow-marker lint rules. Load when one of these rules fires.
---

# Diagram Lint Rule Detail: Edge, Exit/Entry, Corridor, Collinear and Marker Rules

This file holds the `### Rule Detail` bullets for one family of rules. The authoritative
rule table, severities and class escalations stay in `diagram-lint.md`; the bullets below
are moved verbatim from its former `### Rule Detail` section. Sibling files:
`diagram-lint-detail-routing.md`, `diagram-lint-detail-layout.md`,
`diagram-lint-detail-content.md`.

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

- **`edge-protocol` (WARNING)** — *New in 1.16.0; `rule_engine/edge_metrics.py`.* A node endpoint is inside a container when its box is inside the container box (the test `edge-escapes-container` uses); an edge crosses a boundary when its two endpoints are inside different sets of containers. A protocol is a case-insensitive word match from a fixed list (`PROTOCOLS`) in the edge label, or, for a numeric marker, in the matching Flow step (canvas or companion). Limit: a service name that is also a protocol word (`Azure SQL`) counts as a match.

- **`edge-bends` / `back-edges` (WARNING)** — *New in 1.16.0; `rule_engine/edge_metrics.py`.* Bends are direction changes along the route (contact, waypoints, contact), repeats and collinear runs ignored. Thresholds are calibrated on `examples/**`: bend counts over 168 routed edges are 0:39, 1:9, 2:16, 3:88, 4:48; the back-edge share peaks at 4/21 (a landscape) and 2/7 (a summary).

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
  **1.13.0 phase 3 item 17 (F3):** a NON-numeric **text** edge label (a `peering` leg label) that rides a border is reported under the same rule: its centred text box (`geometry.text_label_boxes`, 7.0px/char) is tested against the border via `geometry.check_text_label_on_container_border` (08's `peering` label on the account border); offenders = the label edge and `<container>.<side>`.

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

- **`edge-pair-double-cross` (WARNING)** — *New in 1.26.0. Geometry-enforced.*
  `edge-crossing-excess` is an aggregate cap and `edge-crossing-avoidable` one
  legal swap; neither names a pair that crosses the SAME other edge twice (a
  structural smell: the two edges share a node and their exit/entry faces
  interleave, so no single-edge re-route removes it). For every pair of routable
  edges the rule counts strict H/V crossings with `segments_cross`, the count
  `route_cost` sums; a pair at 2 or more is reported. Reason
  `double-cross:<a>x<b>=<n>,...`, offenders = both ids of each pair, ids sorted,
  so the result is independent of declaration order. Lint-only (NOT in
  `rule_violations` / the solver oracle). Advisory (WARNING) on both classes.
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

- **`edge-endpoint` (WARNING/ERROR)** — *New in 1.7.0.* An edge whose `source`
  or `target` references a non-existent cell, or that has neither, is reported
  with the offending endpoint (`missing-source`, `missing-target`,
  `dangling-source:<id>`, `dangling-target:<id>`). A detached endpoint renders as
  a line to nowhere; the CLI records one status per edge from the parsed model.
  WARNING for `flow`; **raised to ERROR for `landscape`**, where a dense as-built
  must resolve every endpoint (R1.10).

- **`parallel-edge-min-gap` (WARNING, 1.23.0)** — Scoped to `diagram_class: slide`
  and `topology`; inert elsewhere, so no flow or landscape artifact changes.
  Two edges that share no source and no target, and are not one `trunk`, run
  parallel legs over more than 30 px of span and sit at least 20 px (two grid
  steps; closer is `collinear-edges`) but less than the limit apart. The limit is
  the model font that prints at `slide.min_pt` (`slide.font_px_for`, rounded up,
  from the `content_bbox` width and `figure_width_in`), else 24 px. offenders =
  every edge in a pair; reason `parallel-edge-min-gap:<pairs>:min-<gap>px<<limit>px`.
  Pure geometry (`geometry.slide_readability.parallel_edge_gaps`).

- **`marker-overlaps-edge-label` (WARNING, 1.23.0)** — Same scope. A marker disc
  overlaps the text box (`text_label_boxes`) of an edge with a non-numeric label.
  Markers are the `nodemarker-` / `boxmarker-` discs (`DiagramGeometry.decorations`,
  absolute boxes of the decoration cells every other parser skips) and each
  numbered flow marker (a 10 px disc on its anchor, never against its own edge).
  offenders = marker id (`marker-<edge>` for a flow marker) and the edge.

- **`badge-over-arrowhead` (WARNING, 1.23.0)** — Same scope. A `rolebadge-`,
  `attach-`, `nodemarker-` or `boxmarker-` box intersects the last 12 px of an
  edge route, where the arrowhead is drawn (`slide_readability.badge_over_arrowhead`).
  offenders = decoration id and edge id; reason `badge-over-arrowhead:<n>`.
- **`collinear-edges` (supplement, 1.13.0 phase 3 F16 / FB-HM-12)** — The fan-out / fan-in exemption also covers two same-source (same-target) legs on **one face** held apart on distinct bands by `exit-thirds` / `entry-thirds` (they run parallel but never share a contact), e.g. the 08 IGW fan-out, NAT fan-in, RDS fan-in and CloudFront origins. The exemption holds only near the node: legs side by side (under two grid steps apart, not joined at one point) for more than six grid steps are reported under reason `fan-trunk-long:<pairs>` (WARNING, lint-only, not read by the engine's repair passes).
