"""Specs reproduced from a downstream project's as-built diagrams (1.20.0, FB-HM-*).

A north-south CI/CD figure: one external runner that fans out to four services.
The specs are written in code; nothing here reads the downstream files.
"""

from __future__ import annotations

from pathlib import Path

from rule_engine.cli import parse_artifacts
from rule_engine.diagram_layout import Boundary, Edge, Node, build_diagram, builtin_icon
from rule_engine.layout.model import ContainerSpec, DiagramSpec, EdgeSpec, NodeSpec
from rule_engine.layout.pipeline import layout
from rule_engine.linter import lint

_ICON = builtin_icon("shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.lambda;")

_NODES = (
    NodeSpec(id="gitlab-runner", role="saas", lane="actors", region="", slot=0, external=True),
    NodeSpec(
        id="terraform-state",
        role="s3_bucket",
        lane="data",
        region="a",
        slot=0,
        container="region-a",
    ),
    NodeSpec(
        id="container-registry",
        role="ecr",
        lane="platform",
        region="a",
        slot=0,
        container="region-a",
    ),
    NodeSpec(
        id="platform-lambdas",
        role="lambda_function",
        lane="workers",
        region="a",
        slot=0,
        container="region-a",
    ),
    NodeSpec(
        id="fargate-service", role="fargate", lane="workers", region="a", slot=1, container="vpc-a"
    ),
    NodeSpec(
        id="stitching-workflow",
        role="step_functions",
        lane="platform",
        region="a",
        slot=1,
        container="region-a",
    ),
)
_PAIRS = (
    ("gitlab-runner", "terraform-state"),
    ("gitlab-runner", "container-registry"),
    ("gitlab-runner", "platform-lambdas"),
    ("gitlab-runner", "fargate-service"),
    ("container-registry", "fargate-service"),
    ("gitlab-runner", "stitching-workflow"),
)
_CONTAINERS = (
    ContainerSpec(id="account", kind="account", region="", parent=None, label_key="account"),
    ContainerSpec(id="region-a", kind="region", region="a", parent="account", label_key="region"),
    ContainerSpec(id="vpc-a", kind="vpc", region="a", parent="region-a", label_key="vpc"),
)


def cicd_spec(*, minimal: bool = False, flow: tuple[str, ...] | None = None) -> DiagramSpec:
    """The six-node figure, or (``minimal``) the five-node one without the registry."""
    nodes = _NODES
    pairs = _PAIRS
    if minimal:
        nodes = tuple(n for n in _NODES if n.id != "container-registry")
        pairs = tuple(p for p in _PAIRS if "container-registry" not in p)
    edges = tuple(EdgeSpec(f"e{i}", a, b, str(i)) for i, (a, b) in enumerate(pairs, 1))
    steps = (
        flow
        if flow is not None
        else ("Flow", *(f"{i}. {a} to {b} (HTTPS)" for i, (a, b) in enumerate(pairs, 1)))
    )
    return DiagramSpec(
        diagram_id="hm-cicd",
        diagram_name="hm-cicd",
        axis="north-south",
        nodes=nodes,
        edges=edges,
        containers=_CONTAINERS,
        flow_lines=steps,
        title="aws hm-cicd — 111111111111 / us-east-1 | 2026-12-09 | v1",
        flow_steps="box",
        node_labels=tuple(sorted((n.id, n.id) for n in nodes)),
    )


def build_xml(
    spec: DiagramSpec, *, flow_lines: tuple[str, ...] | None = None, **build_kw: object
) -> str:
    """Lay ``spec`` out (non-strict) and build the document the way a project builder does.

    ``build_kw`` is passed on to :func:`build_diagram` (for example ``corner_exits``)."""
    placed = layout(spec, strict=False)
    boundaries = [
        Boundary(
            id=f"boundary-{c.id}",
            label=c.id,
            x=int(placed.containers[c.id].x),
            y=int(placed.containers[c.id].y),
            w=int(placed.containers[c.id].w),
            h=int(placed.containers[c.id].h),
            style="rounded=0;dashed=1;fillColor=none;strokeColor=#545B64;fontColor=#545B64;verticalAlign=top;align=left;",
            kind=c.kind,
        )
        for c in spec.containers
    ]
    nodes = [
        Node(
            id=n.id,
            label=n.id,
            x=int(placed.nodes[n.id].x),
            y=int(placed.nodes[n.id].y),
            render=_ICON,
            external=n.external,
        )
        for n in spec.nodes
    ]
    edges = [
        Edge(
            id=pe.spec.id,
            source=pe.spec.source,
            target=pe.spec.target,
            marker=pe.spec.marker,
            exit=pe.exit,
            entry=pe.entry,
            points=tuple((int(x), int(y)) for x, y in pe.points),
        )
        for pe in placed.edges
    ]
    right = max(int(b.right) for b in placed.containers.values())
    bottom = max(int(b.bottom) for b in placed.containers.values())
    return build_diagram(
        diagram_id=spec.diagram_id,
        diagram_name=spec.diagram_name,
        title=spec.title,
        boundaries=boundaries,
        nodes=nodes,
        edges=edges,
        flow_lines=list(flow_lines if flow_lines is not None else spec.flow_lines),
        flow_steps=spec.flow_steps,
        legend_x=placed.legend_x,
        legend_w=placed.legend_w,
        page_w=max(right, placed.legend_x + placed.legend_w) + 60,
        page_h=bottom + 60,
        pinned_ids=(),
        **build_kw,  # type: ignore[arg-type]
    )


def lint_findings(tmp_path: Path, text: str, name: str = "01-hm.drawio") -> list[dict[str, object]]:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    (art,) = parse_artifacts(str(path))
    return list(lint(art)["findings"])
