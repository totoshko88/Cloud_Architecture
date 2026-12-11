"""The 27-node, 25-edge, 7-group target architecture of a downstream project (1.21.0, A2).

Written from the description in the project's feedback (ids, roles, groups and
edges only); nothing here reads a downstream file. A north-south figure: one VPC
endpoint plus 26 regional nodes in seven captioned south-band groups, one
``band_row`` per row (group 2 owns two rows).
"""

from __future__ import annotations

from rule_engine.layout.model import DiagramSpec, EdgeSpec, NodeSpec
from tests.band_fixtures import CONTAINERS

#: ``(caption, ((band_row, ((node id, role), ...)), ...))`` in declaration order.
GROUPS = (
    (
        "Delivery target, evaluation gate, identity",
        ((0, (("identity", "iam"), ("ecr", "ecr"), ("evals", "solution_agent"))),),
    ),
    (
        "L2 AgentCore platform",
        (
            (
                1,
                (
                    ("runtime", "bedrock_agentcore"),
                    ("memory", "bedrock_agentcore"),
                    ("policy", "bedrock_agentcore"),
                    ("gateway", "bedrock_agentcore"),
                ),
            ),
        ),
    ),
    (
        "L3 solution",
        (
            (
                2,
                (
                    ("generator", "solution_agent"),
                    ("intake", "solution_agent"),
                    ("scripteval", "solution_code"),
                ),
            ),
            (3, (("clipeval", "solution_code"), ("idxcode", "solution_code"))),
        ),
    ),
    (
        "Workflow 1",
        ((4, (("ecs", "ecs"), ("aoss", "opensearch"), ("dynamodb", "dynamodb"))),),
    ),
    (
        "Workflow 2",
        (
            (
                5,
                (
                    ("context", "aws_context"),
                    ("models", "llm_platform"),
                    ("guardrails", "bedrock_guardrails"),
                    ("lambda", "serverless_fn"),
                ),
            ),
        ),
    ),
    (
        "Render, workflow 3, publish",
        (
            (
                6,
                (
                    ("mediaconvert", "mediaconvert"),
                    ("polly", "polly"),
                    ("s3media", "object_store"),
                    ("sfn", "step_functions"),
                ),
            ),
        ),
    ),
    (
        "Operations",
        ((7, (("obs", "cloudwatch"), ("cloudwatch", "cloudwatch"), ("opsagent", "ops_agent"))),),
    ),
)

PAIRS = (
    ("idxcode", "aoss"),
    ("idxcode", "dynamodb"),
    ("sfn", "ecs"),
    ("runtime", "generator"),
    ("generator", "gateway"),
    ("generator", "models"),
    ("scripteval", "guardrails"),
    ("intake", "context"),
    ("gateway", "lambda"),
    ("lambda", "aoss"),
    ("lambda", "dynamodb"),
    ("lambda", "context"),
    ("gateway", "sfn"),
    ("sfn", "mediaconvert"),
    ("ecs", "polly"),
    ("mediaconvert", "s3media"),
    ("clipeval", "models"),
    ("policy", "gateway"),
    ("runtime", "memory"),
    ("identity", "runtime"),
    ("vpce", "gateway"),
    ("ecr", "runtime"),
    ("evals", "runtime"),
    ("obs", "cloudwatch"),
    ("cloudwatch", "opsagent"),
)


#: v0.9 variant (31 nodes, 30 edges): a messaging and configuration band right
#: below the delivery band, and a CloudFront node as the fifth member of the
#: render band. ``appconfig`` is not a draw role yet, so it uses ``ssm``; the
#: edge "cycle control -> SQS" starts at ``generator`` (the figure has no node
#: named cycle control; the source only changes which group the edge leaves).
V09_GROUP = (
    "Messaging and configuration",
    ((1, (("sqs", "message_queue"), ("dlq", "message_queue"), ("appconfig", "ssm"))),),
)
V09_PAIRS = (
    ("sqs", "runtime"),
    ("sqs", "dlq"),
    ("appconfig", "runtime"),
    ("cloudfront", "s3media"),
    ("generator", "sqs"),
)


def _v09_groups() -> tuple:
    """Declaration order: delivery, messaging, then the others one row lower."""
    shifted = [(cap, tuple((r + 1, ms) for r, ms in rows)) for cap, rows in GROUPS[1:]]
    render = shifted[4]
    shifted[4] = (render[0], ((render[1][0][0], (*render[1][0][1], ("cloudfront", "cdn"))),))
    return (GROUPS[0], V09_GROUP, *shifted)


def target_spec(*, v09: bool = False, **kwargs: object) -> DiagramSpec:
    """The figure; ``kwargs`` are extra :class:`DiagramSpec` fields (``band_order=``).

    ``v09=True`` is the 31-node, 30-edge variant."""
    groups = _v09_groups() if v09 else GROUPS
    pairs = (*PAIRS, *V09_PAIRS) if v09 else PAIRS
    nodes = [
        NodeSpec(
            id="vpce",
            role="vpc_endpoint",
            lane="router",
            region="a",
            slot=0,
            container="vpc-a",
            scope="network",
        )
    ]
    slot = 0
    for _caption, rows in groups:
        for band_row, members in rows:
            for nid, role in members:
                nodes.append(
                    NodeSpec(
                        id=nid,
                        role=role,
                        lane="data",
                        region="a",
                        slot=slot,
                        container="region-a",
                        scope="regional",
                        band="south",
                        band_row=band_row,
                    )
                )
                slot += 1
    edges = tuple(EdgeSpec(f"e{i}", a, b, str(i)) for i, (a, b) in enumerate(pairs, 1))
    return DiagramSpec(
        diagram_id="hm-target",
        diagram_name="hm-target",
        axis="north-south",
        nodes=tuple(nodes),
        edges=edges,
        containers=CONTAINERS,
        flow_lines=("Flow", *(f"{i}. {a} to {b} (HTTPS)" for i, (a, b) in enumerate(pairs, 1))),
        title="aws hm-target — 111111111111 / us-east-1 | 2026-12-11 | v1",
        band_groups=tuple(
            (cap, tuple(n for _r, ms in rows for n, _role in ms)) for cap, rows in groups
        ),
        node_labels=tuple(sorted((n.id, n.id) for n in nodes)),
        **kwargs,  # type: ignore[arg-type]
    )
