"""Static IaC ingest into the inventory Snapshot (CloudFormation, Terraform plan/state JSON).

The package parses a template or document as data only (no network, no subprocess, no
``eval``) and writes the existing inventory Snapshot folder plus a sibling
``relationships.json``, so ``rule-engine-draw`` consumes it unchanged. See
``docs/iac-ingest.md``.
"""

from __future__ import annotations
