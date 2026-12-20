---
inclusion: always
---

# Diagram Standards

These rules govern every architecture diagram the Diagram Generator produces, across all five provider profiles (`aws`, `azure`, `gcp`, `oci`, `generic`). They are always on: every agent turn inherits them. Given the same inputs, any conforming agent must produce a diagram that passes the lint ruleset in `diagram-lint.md`.

## Index of the parts

The standards are split into part files so each load stays small. This file keeps the rules that apply to every diagram (the Quick Checklist below); each part is loaded when its topic matters. Section names are unchanged, so a reference such as `diagram-standards.md` → *Lane Order* resolves through the table.

| Part file | Sections |
| --- | --- |
| `diagram-standards-types.md` | Source Format: draw.io is canonical (decision D1); Diagram Orientation (axis by diagram type); PlantUML Syntax Constraints; Lane Order; Node Limit and Split Rule; Diagram Class (flow vs landscape); Choosing the diagram type after inventory (simple / summary / landscape); Topology and comparison classes (`diagram_class: topology | comparison`, 1.20.0, opt-in); Slide class (`diagram_class: slide`, 1.20.0, opt-in); C4 layering & progressive disclosure (guidance); Diagram-type taxonomy (`diagram_type`, guidance); Accuracy over simplicity; retire inaccurate diagrams (guidance) |
| `diagram-standards-content.md` | Grouping strategies (guidance); Inventory completeness → diagram (draw what was enumerated); Overlay Vocabulary (findings / state); Node Quoting Rule; Mandatory Edge Labels; Numbered Flow Legend |
| `diagram-standards-routing.md` | Edge Routing |
| `diagram-standards-layout.md` | Container Padding; Container Nesting (proper nesting, no sibling overlap); Canvas quality (Theme 25); External actors and on-premises sit OUTSIDE the cloud boundaries |
| `diagram-standards-geometry.md` | Service Scope Placement (VPC-scoped vs Regional vs Global); Layout Geometry (canonical, all providers); Icon Fidelity (one role per distinct service); Accessibility & Contrast; Documentation IP Ranges (network diagrams); Raster Alt Text; The Mandatory Artifact Triple; Raster Export Dimensions; Title Cell Format; Mandatory Legend Block; Multi-cloud Composition |
| `diagram-standards-live.md` | Live Agent Generation (hand-authored `.drawio`) |

`## Edge Routing` starts in `diagram-standards-routing.md` and continues (its directional convention and named patterns) at the top of `diagram-standards-layout.md`.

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

