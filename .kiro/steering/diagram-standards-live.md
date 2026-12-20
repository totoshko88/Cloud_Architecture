---
inclusion: auto
name: diagram-standards-live
description: Diagram standards part 6 covers how to hand-author a .drawio file live. Load when writing draw.io XML by hand.
---

# Diagram Standards: Live Agent Generation (hand-authored .drawio)

Part of the diagram standards; the index and the Quick Checklist are in `diagram-standards.md`.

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
