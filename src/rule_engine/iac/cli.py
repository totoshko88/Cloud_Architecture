"""``rule-engine-ingest``: static IaC template -> inventory Snapshot.

Exit codes: 0 written; 2 usage error, unsafe or over-budget input, secret-shaped
content, or ``--strict-types`` with an unmapped type. Diagnostics go to
``failures.json`` inside the Snapshot and a summary to stderr.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from rule_engine.iac import bicep_arm, cloudformation, terraform_hcl, terraform_json
from rule_engine.iac.emit import (
    DEFAULT_STAMP,
    EmitResult,
    check_segment,
    check_stamp,
    write_snapshot,
)
from rule_engine.iac.limits import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_RESOURCES,
    IngestError,
    Limits,
)
from rule_engine.iac.model import IacGraph
from rule_engine.iac.typemap import load_type_map

EXIT_OK = 0
EXIT_ERROR = 2
_SOURCES = ("cloudformation", "terraform", "bicep", "arm")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rule-engine-ingest",
        description=(
            "Read an infrastructure-as-code template, Terraform plan / state JSON or .tf files as data (no network, no "
            "subprocess) and write an inventory Snapshot plus relationships.json "
            "for rule-engine-draw."
        ),
    )
    p.add_argument("--from", dest="source", required=True, choices=_SOURCES)
    p.add_argument(
        "--input",
        action="append",
        required=True,
        metavar="FILE",
        help="template, Terraform plan / state JSON, .tf file or directory (repeatable)",
    )
    p.add_argument(
        "--out", required=True, metavar="DIR", help="directory that receives the Snapshot folder"
    )
    p.add_argument(
        "--provider",
        default=None,
        choices=("aws", "azure"),
        help="default: aws, or azure for --from bicep",
    )
    p.add_argument(
        "--boundary-id", default=None, help="default: the --from value (cloudformation, terraform)"
    )
    p.add_argument("--region", default="unspecified")
    p.add_argument(
        "--stamp",
        default=DEFAULT_STAMP,
        help="folder stamp YYYY-MM-DD_HHMM (default: a fixed constant, never the clock)",
    )
    p.add_argument(
        "--strict-types", action="store_true", help="exit 2 when any resource type is unmapped"
    )
    p.add_argument(
        "--topology",
        action="store_true",
        help="also write topology.json (VPC / subnet containers and node placement) "
        "for `rule-engine-draw --topology`",
    )
    p.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    p.add_argument("--max-resources", type=int, default=DEFAULT_MAX_RESOURCES)
    return p


def _summary(result: EmitResult) -> list[str]:
    plan = result.plan
    lines = [
        f"rule-engine-ingest: {plan.drawn} drawn, {len(plan.not_drawn)} not drawn, "
        f"{plan.edges} edge(s)"
    ]
    for d in plan.not_drawn:
        if d.reason == "unmapped":
            lines.append(f"  unmapped: {d.address} ({d.native_type})")
    lines.append(f"  details: {result.snapshot_dir / 'failures.json'}")
    return lines


def _provider(chosen: str | None, source: str) -> str:
    wanted = "azure" if source == "bicep" else "aws"
    if chosen not in (None, wanted):
        raise IngestError(
            f"--from {source} reads {wanted} templates; --provider {chosen} is refused"
        )
    return wanted


def _parse(source: str, paths: list[Path], limits: Limits, type_names: list[str]) -> IacGraph:
    if source == "bicep":
        return bicep_arm.parse_files(paths, limits, type_names)
    if source == "cloudformation":
        return cloudformation.parse_files(paths, limits)
    hcl = [p for p in paths if terraform_hcl.is_hcl_input(p)]
    if hcl and len(hcl) != len(paths):
        raise IngestError(
            "Terraform .tf files / directories and plan or state JSON cannot be mixed"
        )
    if hcl:
        return terraform_hcl.parse_paths(hcl, limits)
    return terraform_json.parse_files(paths, limits)


def _run(args: argparse.Namespace) -> int:
    limits = Limits(max_bytes=args.max_bytes, max_resources=args.max_resources)
    source = "bicep" if args.source == "arm" else args.source
    boundary = check_segment(
        source if args.boundary_id is None else args.boundary_id, "--boundary-id"
    )
    region = check_segment(args.region, "--region")
    stamp = check_stamp(args.stamp)
    provider = _provider(args.provider, source)
    rows = load_type_map(provider)
    graph = _parse(source, [Path(x) for x in args.input], limits, sorted(rows))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    result = write_snapshot(
        graph, rows, out, boundary, region, stamp, args.topology, source, provider
    )
    print(result.snapshot_dir)
    print(result.relationships_path)
    if result.topology_path is not None:
        print(result.topology_path)
    print("\n".join(_summary(result)), file=sys.stderr)
    unmapped = [d for d in result.plan.not_drawn if d.reason == "unmapped"]
    return EXIT_ERROR if args.strict_types and unmapped else EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    args = _parser().parse_args(list(argv) if argv is not None else None)
    try:
        return _run(args)
    except IngestError as exc:
        print(f"rule-engine-ingest: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
