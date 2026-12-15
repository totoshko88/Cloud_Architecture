"""Closest-icon table (1.23.0, FB-55).

``mappings/icon-closest.yaml`` lists, per provider, the services whose own icon the official
pack does not ship and the existing glyph a diagram draws instead (a GCP category icon for
Cloud CDN, the pre-Entra Azure glyph for Entra ID). :func:`closest_match` tells ``icon-honesty``
that a node is drawn with such a stand-in, so a substitution is reported as ``closest-icon`` or
``legacy-icon`` and is never read as the service's own icon. The table never changes what a
builder draws.

shortcut: only the bundled table is read; a ``mappings/local`` overlay is not merged. Upgrade
when a workspace needs its own stand-ins.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from rule_engine.constants import resolve_bundled_dir

__all__ = [
    "CLOSEST_FILE",
    "STATUS_CLOSEST",
    "STATUS_LEGACY",
    "ClosestEntry",
    "closest_entries",
    "closest_for_role",
    "closest_match",
]

CLOSEST_FILE = "icon-closest.yaml"
STATUS_CLOSEST = "closest"
STATUS_LEGACY = "legacy"

_NON_WORD = re.compile(r"[^0-9a-z]+")


@dataclass(frozen=True)
class ClosestEntry:
    """One stand-in: ``icon`` (a reference fragment) drawn for a service named in ``services``."""

    provider: str
    icon: str
    services: tuple[str, ...]
    exact: str
    status: str
    role: str = ""


def _words(text: str) -> str:
    """Casefolded words of ``text`` joined by single spaces, padded so a phrase matches whole words."""
    return f" {_NON_WORD.sub(' ', text.casefold()).strip()} "


@lru_cache(maxsize=4)
def _load(path: Path) -> tuple[ClosestEntry, ...]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: list[ClosestEntry] = []
    for provider, rows in sorted((data.get("closest") or {}).items()):
        for row in rows or []:
            out.append(
                ClosestEntry(
                    provider=str(provider),
                    icon=str(row["icon"]),
                    services=tuple(str(s) for s in row["services"]),
                    exact=str(row["exact"]),
                    status=str(row.get("status", STATUS_CLOSEST)),
                    role=str(row.get("role", "")),
                )
            )
    return tuple(out)


def closest_entries(path: Path | None = None) -> tuple[ClosestEntry, ...]:
    """Every table entry, in file order (providers sorted)."""
    return _load(path or resolve_bundled_dir("mappings") / CLOSEST_FILE)


def closest_for_role(provider: str, role: str) -> tuple[ClosestEntry, ...]:
    """The entries that name ``role`` for ``provider`` (empty when the role has its own icon)."""
    return tuple(e for e in closest_entries() if e.provider == provider and e.role == role)


def closest_match(reference: str, label: str) -> ClosestEntry | None:
    """The entry whose icon is ``reference`` and whose service the ``label`` names, else ``None``.

    Both must hold: a node labelled "Networking" on the same glyph is not a stand-in."""
    words = _words(label)
    for entry in closest_entries():
        if entry.icon in reference and any(_words(s) in words for s in entry.services):
            return entry
    return None
