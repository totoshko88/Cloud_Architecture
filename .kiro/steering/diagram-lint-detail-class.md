---
inclusion: auto
name: diagram-lint-detail-class
description: Diagram Class escalation table (flow vs landscape severities) for the lint rules. Load when a rule severity differs between flow and landscape.
---

# Diagram Lint: Diagram Class Table

Moved verbatim from `diagram-lint.md`, which keeps the `## Lint Rules` table. `ruleset.read_rule_table_text` joins the two files for the sync tests.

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

