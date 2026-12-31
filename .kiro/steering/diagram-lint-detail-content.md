---
inclusion: auto
name: diagram-lint-detail-content
description: Detail for frontmatter, companion, flow-legend, overlay, naming, class and slide lint rules. Load when one of these rules fires.
---

# Diagram Lint Rule Detail: Content, Overlay, Class and Metadata Rules

This file holds the `### Rule Detail` bullets for one family of rules. The authoritative
rule table, severities and class escalations stay in `diagram-lint.md`; the bullets below
are moved verbatim from its former `### Rule Detail` section. Sibling files:
`diagram-lint-detail-routing.md`, `diagram-lint-detail-layout.md`,
`diagram-lint-detail-content.md`.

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
- **`flow-steps-long` (WARNING, 1.27.0)** — The mirror of `flow-steps-off-canvas`. diagram-standards calls a Flow list of more than about 12 steps in one box a readability defect and lists three remedies (split the diagram, group the list into sections, keep an index on the canvas and the steps in the companion), but nothing reported it. The rule fires when the class is `flow`, the steps are drawn on the canvas (`flow_source == canvas`) and there are more than 12 distinct step numbers (a range line such as `1-13.` counts every step). A landscape, any non-flow class, a companion-held list and a short list are unaffected. offenders = none; reason `flow-steps-long:<n>`.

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

- **`icon-honesty` (WARNING)** — *New in 1.22.0 (FB-69, FB-89).* `icon_refs.honesty_findings` compares each node's icon references with its label and the diagram title. `generic-fallback`: the title's first token is `aws`, `azure`, `gcp` or `oci` and every reference of the node is a neutral stencil (a plain labelled box is not judged: it is also the look of external-system and C4 nodes). `vendor-mismatch`: the label names exactly one vendor (AWS/Amazon, Azure, GCP, OCI; company and product names such as Oracle DB or Google Workspace are not vendor claims) and the icon belongs to a different one (from `resIcon`, an azure2 path, an OCI slug or the vendor directory of an asset path). A label naming two vendors, none, or an icon of no vendor is not judged. `closest-icon` / `legacy-icon` (1.23.0, FB-55): the label names a service listed in `mappings/icon-closest.yaml` (Cloud CDN, Cloud Armor, Entra ID, Site Recovery and the like) and the node carries the stand-in glyph the table names, a category icon or a pre-rename glyph. The table never changes what is drawn. `rule-engine-verify-icon` reports the same findings. Advisory only.
- **`caption-icon-match` (WARNING)** — *New in 1.23.0 (FB-112).* `mappings/service-aliases.yaml` lists, per group of roles, the names a caption uses for a service ("Amazon S3", "Blob Storage", "ALB"); `service_names.caption_roles` maps a caption to those roles. The icon's own roles come from the reverse icon index (`_node_roles_by_icon`, which already folds in a shared glyph and `covers:`). A node is reported when both sets are non-empty and disjoint (an SQS icon captioned "Lambda"). A caption is judged line by line and only when the whole line, after the vendor prefix, parentheses, an instance suffix (`az1`, `2`, `b`) and the `qualifiers` words, is one service name, so "Orders API" and "ECS on Fargate" are never judged. A node `icon-honesty` already reports (a stand-in glyph from `icon-closest.yaml`) is skipped, as are C4 diagrams. Reason `<id>:icon-is:<roles>,caption-names:<roles>`, `;`-joined; offenders the cell ids. The alias table is data: fix a false positive by adding the role to the entry's `roles`, not by editing the diagram.
- **`step-target-drawn` (WARNING)** — *New in 1.23.0 (FB-124).* The reverse of `flow-step-undrawn` (a step no edge carries): a Flow step that names a service in `service-aliases.yaml` ("Route 53", "load balancer", "SQS") while no node of that kind is drawn. A node counts by its icon's roles, by the roles its whole caption names, or by any service name inside its caption ("EventBridge schedules"), anywhere in the diagram (an edge need not carry the step marker). A step that says `(not drawn)` is skipped, as is a diagram where no node resolves to a role. An entry with `step: false` is never looked for in prose. Reason `step-<N>:<name>`, `;`-joined; offenders `step-<N>`. The failover entry-point pattern of FB-124 is not covered.
- **`multi-az-service-duplicated` (WARNING)** — *New in 1.23.0 (FB-112).* `mappings/service-scope.yaml` lists `regional_multi_az` roles (load balancer, DNS, CDN, object store, queue: one resource serves every AZ) and `zonal` roles (EC2 instance). AZ frames are containers whose style classifies to exactly `availability_domain`. `multi-az-duplicated:<stem>`: two or more nodes with one role set and one caption stem (`service_names.caption_stem`: instance suffixes such as `az1` dropped, so `ALB-az1` and `ALB-az2` match, `ALB primary` and `ALB standby` do not) sit in different AZ frames of one parent container. `zonal-outside-az`: a zonal node sits in no AZ frame while the diagram draws some. A node is judged only when every role of its icon is in one group, so databases and caches (primary and standby) are never judged; `external=1` nodes, C4 diagrams and diagrams without AZ frames are silent. Offenders: cell ids.
- **`implausible-flow` (WARNING)** — *New in 1.23.0 (FB-112).* A deny-list in `mappings/flow-deny.yaml`: each row names a source group, a target group and a reason; a group is a set of icon roles (all roles of the node must be in it) or caption words (`iac`: CloudFormation, Terraform, ...). A row may carry `label_words`; a numeric marker is read as its Flow step. Each matching edge is reported once, reason `<edge>:implausible-flow:<src>-><dst>`. An unresolved role or an unlisted pair is silent. It is not an allow-list.
- **`callout-duplicates-flow` (WARNING)** — *New in 1.24.0 (FB-126).* A callout (a text cell with `overlay=callout`) that restates a Flow step: token Jaccard >= 0.8 between the callout, or one of its lines, and a Flow line, digits and stop words dropped; a text under three tokens is never compared. Only `diagram_class: slide` and `topology`. Reason `<id>:step-<n>`; offenders the callout ids. Shorten the callout or delete the step it repeats.
- **`callout-anchor-distance` (WARNING)** — *New in 1.24.0 (FB-126).* A callout more than 240 px (about three icon pitches) from the node or container it explains. The anchor is the `kiroAnchor=<id>` token that `build_diagram(callouts=...)` writes from `CalloutSpec.anchor` (`Callout.anchor`); a callout without one, or with an undrawn anchor, is skipped. Only `slide` and `topology`. A right-margin callout is by design in a column: use `side="below"` or move it. Reason `<id>:anchor-<anchor>:<gap>px`.
- **`fact-unsourced` (WARNING)** — *New in 1.24.0 (FB-131).* A callout states a year from 2000 to 2039, `since <month> <year>`, or a quantified figure (`typically|up to|under|<|>` + number + `s|ms|min|%`) that no row of the companion `facts:` block backs. A row is `{text, source, as_of}`: `source` an http(s) URL, `as_of` an ISO date, and `text` must contain the claim words (case and spacing aside). Bare numbers, counts ("3 AZs") and CIDRs are not claims. `rule-engine-draw --facts FILE` writes the block and a `## Facts` section only when the file is given. Reason `<id>:<claim>`.
- **`indistinguishable-role-glyphs` (WARNING)** — *New in 1.14.0 (RE-FB-002).*
  AWS pack 07312026 ships no Guardrails or Knowledge Bases glyph, so
  `bedrock_guardrails` and `bedrock_kb` draw the base Bedrock icon, and
  AgentCore's own icon is near-identical at 48px. A mapping entry may declare
  `glyph_family` (glyphs that read as one) and `badge` (a short tag such as
  `GR` / `KB`). When two roles of one family share a canvas, `build_diagram`
  emits `role=<name>` on each and draws the badge (`rolebadge-<id>`, an opaque
  white tag in the icon's top-right corner, bold 12px). The rule reports a
  family where two or more roles are still unbadged.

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

- **`companion-elements` (WARNING)** — *New in 1.15.0.* The companion is the prose a reader gets with the picture, so what the picture shows must be named in it. Both sides are compared on **normalised text**: casefolded, every run of non-alphanumerics collapsed to one space, matched on whole words (`API Gateway` matches `api-gateway`, not `apigateway`). **A node label appears** when its normalised text, or that of any one line of a multi-line label, or the label without a trailing `-standby`, is a substring of the normalised companion body (frontmatter excluded; headings, tables and code are part of the body). **A Flow step appears** when its number is cited in the companion prose (`marker 7`, `step 3`, `(5)`, as `companion-marker-ref` reads them, plus a range such as `markers 1-9`) or its description text is quoted. Steps are judged only for a diagram whose companion cites at least one marker, and never when the steps themselves live in the companion (`flow_steps='document'`), and only the steps an edge marker draws. Conservative by design: `landscape` diagrams are skipped (the companion summarises 30-50 nodes, it does not enumerate them), a label with no alphanumerics is skipped, and a bare numbered list is not taken as a step list. A diagram whose node labels are cell ids (`lb-primary`) is flagged until the companion names them: the finding is correct, name them in the prose.

- **`node-naming` (WARNING)** — *New in 1.15.0; definitions in `rule_engine/naming.py`.* **Duplicates:** the label is normalised (casefolded, whitespace collapsed, a hyphen soft-wrap rejoined, a trailing `-standby` removed); two nodes with one key under the **same parent container** are reported. The same label under different containers is a legitimate mirror (primary and passive region) and is not. **Mixed casing:** a label has a style only when it is `kebab-case`, `snake_case`, `camelCase` (one token), or several words starting upper-case (`Title Case`, which includes acronyms such as `API Gateway`) or lower-case (`lower case`). A single plain word (`Lambda`, `RDS`) has none, since one word cannot tell the styles apart. With two or more styles present, the nodes outside the most frequent style (ties: the style that sorts first) are the offenders. No acronym allow-list is needed, so none is shipped. Over the shipped examples it reports 0 duplicates and no mixed casing; the 11 findings are in SEP test fixtures that mix `Title Case` service names with kebab-case resource names.

- **`colour-blind` (WARNING)** — *New in 1.16.0; `rule_engine/cvd.py`.* Colours are grouped per `strokeColor` (an edge without one is black; `none` and unresolvable colours are skipped). A pair of groups is flagged when it is distinct to normal vision and merges under at least one simulated deficiency, unless the two groups have no channel signature in common: dashed or solid, `dashPattern`, `strokeWidth`, `startArrow` / `endArrow`, and a non-numeric label (a numbered flow marker is not a channel, every edge has its own). The Legend is text and names colours in words, so it is judged through the cells it describes, not on its own. Offenders are the cell ids of both groups, sorted.

- **`stale-diagram` (WARNING)** — *New in 1.16.0.* `next_review_date` is a required companion key already (`kb-frontmatter.md`); the rule compares it, as an ISO date, with `Artifact.today`. `rule-engine-lint --today YYYY-MM-DD` sets it; without the flag the CLI passes today's local date. The rule itself never reads the clock, so a test or a golden passes a fixed date.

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

- **`source-format` (ERROR)** — *New in 1.7.0.* draw.io is the only publishable
  diagram source (decision D1): every architecture diagram in the corpus and the
  mandatory triple are draw.io. A diagram authored in a non-canonical source
  (`.puml` / `.mmd`) is discovered by `--all` as a diagram Artifact with its
  `source_format` set and blocked with a `source-format` ERROR, so a PlantUML or
  Mermaid file is not published as-is but converted to a `.drawio` triple (R10.3).
- **`node-marker` (WARNING)** — *Parse-enforced, 1.22.0.* A node or container marker (`nodemarker-<node>-<i>` / `boxmarker-<box>-<i>` decoration cells, skipped by every parser like the role badge) is judged on its text. Three reasons, one hit each, offenders the marker cell ids: `too-long:<m,...>` (more than `MARKER_MAX_CHARS` = 4 characters, the disc is sized for that), `duplicate:<m,...>` (one text on two cells, or a number an edge also carries as its marker, which would read as one step drawn twice), `undocumented:<m,...>` (no Flow line numbering the step, no Legend or Flow line opening with `<m>.`, `<m>)`, `<m>:` or `<m> =`; skipped when neither the Flow nor the Legend was parsed). `flow-step-undrawn` counts a numeric node or container marker as the drawing of its step, so a step that is a node property (the start of a journey with no incoming edge) needs no `(not drawn)`. WARNING on both classes. Diagrams with no marker are unaffected.
- **`edge-mode-legend` (WARNING)** — *Parse-enforced, 1.22.0.* `Edge.mode` (`pull`, `return`, `loop`) and `Edge.control` (a dotted line, `dashPattern=1 3`, distinct from dashed, peering and unconfirmed) are opt-in. A moded edge is skipped by `edge-direction` and not counted as a back-edge by `back-edges`, for that edge only: the contact faces it uses are the author's choice, and the ERROR stays for every unmarked edge. The edge cell carries `edgemode=<mode>` / `edgekind=control`; the rule needs each used term (`pull`, `return`, `loop`, `control`) as a whole word in a Legend or Flow line (`undocumented:<terms>`; skipped when neither was parsed). `build_diagram` with `legend_lines=None` adds the standard line (`diagram_layout.EDGE_MODE_LEGEND_LINES`); `edge_mode_legend_lines(edges)` builds it for an explicit Legend. `layout()` still routes a moded edge as before: the mode relaxes the check, it does not change the router. `rule-engine-relayout` keeps both fields. Combining `control` with `peering` or `unconfirmed` raises `ValueError`.
- **`edge-crosses-container-label` (WARNING)** — A routed edge's polyline runs **along a Boundary container's top caption band** (a corridor slicing a `vpc-…`/`az-…` label). The caption width is sized from its text, so a run clearing a short caption is not flagged; only a long horizontal run along the caption trips. **Caption-overflow escape (guidance, Theme 3):** when a MANDATED long caption (e.g. `provider account / region`) is attached to a boundary that is *necessarily* small (a single-node boundary), the caption text overflows the box on both sides, so an unavoidable top-entry crossing is a caption-overflow artifact, not a routing defect — treat it as an accepted WARNING rather than re-routing into a worse finding (a 4th left-face entry → `entry-thirds`) or shortening a required caption. The sanctioned structural fix is a **wrapped / two-line boundary caption** so it no longer overflows horizontally; until the builder emits one, the overflow crossing is the lesser evil. (Guidance only — no change to the WARNING condition.) **1.13.0:** the caption extent is `text_metrics.container_caption_extent` (the style's `spacingLeft` + 2 x `spacing` + longest line x 7.0px), **not capped at the box width**, so the part of a caption that runs past its border is judged too; and a decorative `flowgroup-*` / `bandgroup-*` caption strip (22 / 28px) is judged the same way (offender `group:<id>`). **1.13.0 phase 3 (item 6, F1):** the group exemption is scoped to a member's own **final approach leg** — the single segment incident to the in-group endpoint, which must cross the caption band to reach its member. A member edge that RUNS ALONG the group caption (06 e8 lti→Atlas, 07 e7 through "Async") is now flagged like any other route; only the clean drop/entry into the member is exempt.

- **`container-caption-empty` (WARNING)** — *New in 1.27.0. Geometry-enforced.* A Boundary
  container, or a `flowgroup-*` / `bandgroup-*` box, whose caption (the cell `value`) is empty
  after HTML tags and `&nbsp;` are removed. Every grouping container is named, so a reader can
  say what the box is (Azure Well-Architected: "label ... each grouping container"). Reason
  `caption-empty:<n>`; offenders = the unlabelled boxes. `layout()` always captions a
  container, so engine output never trips it; it reports hand-authored or hand-edited boxes.
- **`container-caption-struck` (WARNING)** — *New in 1.25.1. Geometry-enforced.* A container
  caption sits inside its box's top edge, a strip `CONTAINER_LABEL_BAND` (30px) tall. A border
  of another Boundary container, or of a `flowgroup-*` / `bandgroup-*` box, passing strictly
  inside that caption text rectangle (`container_caption_rect`, the geometry
  `edge-crosses-container-label` and `container-caption-overflow` use) strikes the name out.
  Case that added it: `band_group_cells` draws a band group 48px above its first member row
  while a region was sized with a 60px top pad, so the group's top border landed 12px under
  the Region top (5 of 10 Hypermark diagrams). A border on the rectangle's top or bottom edge
  does not count; only top-aligned captions are judged. `layout.place.size_containers` now
  reserves the group offset (top pad 90 when a group starts the container), so engine output
  never trips it. Reason `caption-struck:<n>`; offenders = border owners and struck boxes.
