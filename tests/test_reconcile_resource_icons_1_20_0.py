"""FB-FDE-4: a resource-level icon (``Res_*``) covers the neutral role it depicts."""

from __future__ import annotations

from pathlib import Path

from rule_engine import mapping_tree, reconcile
from rule_engine.constants import DRAW_ROLES

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "examples/aws/inventory-aws-123456789012-us-east-1-2026-09-22_1430"
DIAGRAM = ROOT / "examples/aws/01-aws-agent-platform.drawio"


def test_golden_is_reconcile_clean_for_the_landscape_class() -> None:
    report = reconcile.reconcile(SNAPSHOT, DIAGRAM, "aws", coverage_class="landscape")
    assert report.omissions == []


def test_every_covers_entry_names_a_valid_role() -> None:
    covers = reconcile._mapping_covers("aws")
    assert covers
    for role, targets in covers.items():
        assert targets and all(t in DRAW_ROLES for t in targets), role


def test_every_resource_icon_of_a_neutral_role_declares_covers() -> None:
    data = mapping_tree.load_provider_mapping("aws")
    resources = data["resources"]
    for role in (
        "s3_bucket",
        "s3_bucket_with_objects",
        "lambda_function",
        "ec2_instance",
        "rds_instance",
        "sqs_queue",
        "alb",
        "nlb",
    ):
        assert resources[role].get("covers"), role


def test_resource_icon_signature_reverse_maps_to_the_neutral_role() -> None:
    index = reconcile._reverse_role_index("aws")
    sig = reconcile._mapping_style_signatures("aws")["lambda_function"]
    assert {"lambda_function", "serverless_fn"} <= index[sig]
