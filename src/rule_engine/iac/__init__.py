"""Static infrastructure-as-code ingest into the inventory Snapshot (PR 1: CloudFormation).

The package parses a template as data only (no network, no subprocess, no
``eval``) and writes the existing inventory Snapshot folder plus a sibling
``relationships.json``, so ``rule-engine-draw`` consumes it unchanged. See
``docs/iac-ingest.md``.
"""

from __future__ import annotations
