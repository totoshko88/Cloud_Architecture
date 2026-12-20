---
inclusion: auto
name: diagram-standards-geometry
description: Diagram standards part 5 covers service scope placement, layout geometry, icon fidelity, accessibility, IP ranges, artifact triple, raster export, title cell, legend block. Load when sizing, exporting or titling a diagram.
---

# Diagram Standards: Service Scope, Geometry, Accessibility, Export, Title and Legend

Part of the diagram standards; the index and the Quick Checklist are in `diagram-standards.md`.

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
