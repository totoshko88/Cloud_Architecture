"""Text of the Manifest written for an ARM JSON (compiled Bicep) ingest."""

from __future__ import annotations

from datetime import date, timedelta


def arm_manifest(boundary: str, region: str, stamp: str, file_count: int, drawn: int) -> str:
    """``00-MANIFEST.md`` for ``--from bicep``; the frontmatter follows kb-frontmatter.md."""
    day = date(int(stamp[:4]), int(stamp[5:7]), int(stamp[8:10]))
    review = day + timedelta(days=180)
    return f"""---
id: azure-{boundary}-manifest-{stamp}
title: IaC ingest Manifest {boundary}
kb_namespace: cloud-architecture
section: inventory-snapshots
category: manifest
status: draft
updated: {day.isoformat()}
owner: platform-engineering
author: rule-engine-ingest
next_review_date: {review.isoformat()}
tags:
  - azure
  - inventory
  - snapshot
  - iac
  - bicep
related_docs: []
---

# IaC ingest Manifest {boundary}

## Overview

This Manifest is the root record of an inventory Snapshot that was produced by a static read of an ARM template, the JSON that the Bicep compiler writes, and not by enumerating a live subscription. The Bicep compiler was not run, nothing was fetched and no Azure API was called, so no provider state was read or changed. The Snapshot holds {drawn} resource(s) that map to a diagram role. Every other template resource is listed with its reason in failures.json instead of being dropped. The metadata is limited to the resource id, the declared type, literal tags and a digest of the properties, and no property value or parameter default is copied into any file, so secret values never reach the Snapshot.

## Main Content

The seven mandatory Manifest fields are recorded below. The resources come from the template declarations only, so their ids are symbolic names, or the type and name taken from the template, and not Azure resource ids. Template functions are not evaluated. The folder stamp is a fixed value unless it was set on the command line, because a template has no collection time.

| Field | Value |
| --- | --- |
| provider | azure |
| boundary_id | {boundary} |
| region_set | {region} |
| caller_identity | iac-ingest (static parse, no credentials) |
| tool_versions | rule-engine-ingest static parser, no external tool |
| file_count | {file_count} |
| delta_instructions | Re-run the ingest on the new template and compare by resource id |

## Troubleshooting

If rule-engine-check-snapshot reports a file count warning, re-run the ingest instead of editing this file, because the count is computed from the files written. A resource that is missing from the diagram is listed in failures.json with the reason it was not drawn: unmapped means the type has no row in mappings/iac-types.yaml, ignored and plumbing mean the resource is never a node, and container means network grouping. A copy loop is one node for all of its instances, and a condition means the resource may not exist in a given deployment. A reference built from a template function is noted as unresolved and is not guessed. If the ingest refuses a file, the message says whether it is Bicep source that must be compiled first.

## See Also

The inventory-standards document defines the Snapshot folder name, the Manifest fields and the per-domain files. The diagram generator reads this folder through rule-engine-draw with the azure provider, and the relationships.json file written next to the Snapshot folder supplies the edges, taken from dependsOn entries and resourceId calls with literal arguments. The iac-types mapping file lists which Azure types are drawn, collapsed into edges, ignored or reported. The iac-ingest guide in the docs folder explains the safety rules of the static reader, the budgets that bound the input size, and the known limits, including that Bicep source files are not read and that nested deployment parameters are not followed.
"""
