"""Generated icon-pack manifest (1.23.0, FB-54).

``mappings/icon-packs.json`` states, per pack, which bytes the committed ``icon-index.json``
was built from: the pack name, its ``version`` and ``released`` date, the archive URL, the
pinned ``sha256`` and ``size``, and the licence note. It is derived only from
``mappings/asset-sources.yaml`` (no unpacked pack is needed), so ``rule-engine-build-icon-sets
--check`` can verify it even when a download failed. ``icon-index.json`` ``pack_summary`` is
unchanged and keeps its own ``count`` and ``sha256``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

__all__ = ["MANIFEST_FILE", "build_manifest", "manifest_to_json"]

#: File name of the committed manifest, beside ``icon-index.json``.
MANIFEST_FILE = "icon-packs.json"

#: Keys copied from each provider block of ``asset-sources.yaml`` (missing ones become ``""``).
_FIELDS = ("pack", "version", "released", "url", "sha256", "size", "license", "unpack_to")


def build_manifest(sources_path: Path) -> dict[str, Any]:
    """The manifest payload for ``asset-sources.yaml``: ``{"version": 1, "packs": {...}}``."""
    data = yaml.safe_load(sources_path.read_text(encoding="utf-8")) or {}
    packs: dict[str, dict[str, Any]] = {}
    for key, spec in sorted((data.get("providers") or {}).items()):
        if not isinstance(spec, dict):
            continue
        packs[str(key)] = {
            field: (spec.get(field) if field == "size" else str(spec.get(field) or ""))
            for field in _FIELDS
        }
        if not packs[str(key)]["size"]:
            packs[str(key)]["size"] = 0
    return {"version": 1, "packs": packs}


def manifest_to_json(payload: dict[str, Any]) -> str:
    """Stable, sorted JSON with a trailing newline (the committed form)."""
    return json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
