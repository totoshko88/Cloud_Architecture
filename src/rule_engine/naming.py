"""Node naming hygiene helpers for the ``node-naming`` lint rule (1.15.0).

Pure functions over ``(cell id, label, parent id)`` tuples.

* **Duplicates**: two nodes with the same normalised label (casefolded,
  whitespace collapsed, a trailing ``-standby`` removed) under the same parent
  container. The same label under different containers is a legitimate mirror
  (primary and passive region) and is not reported.
* **Mixed casing**: labels fall in one of five styles; single-word labels
  (``Lambda``, ``RDS``, ``lb``) have no style because one word cannot tell
  ``Title Case`` from ``kebab-case``. When a diagram has two or more styles, the
  nodes outside the most frequent one are reported (ties go to the style that
  sorts first). No acronym list is needed: an all-caps word starts upper-case,
  so ``API Gateway`` is title style like ``Api Gateway``.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence

STYLE_KEBAB = "kebab-case"
STYLE_SNAKE = "snake_case"
STYLE_CAMEL = "camelCase"
STYLE_TITLE = "Title Case"
STYLE_LOWER = "lower case"

_KEBAB = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+$")
_SNAKE = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)+$")
_CAMEL = re.compile(r"^[a-z][a-z0-9]*(?:[A-Z][a-z0-9]*)+$")


_SOFT_WRAP = re.compile(r"([-_])\s*\n\s*")


def _unwrap(label: str) -> str:
    """Rejoin a hyphen/underscore soft wrap (``agent-\\nplatform``)."""
    return _SOFT_WRAP.sub(r"\1", label)


def normalise_label(label: str) -> str:
    """Key for duplicate detection."""
    text = " ".join(_unwrap(label).casefold().split())
    return text.removesuffix("-standby").strip()


def casing_style(label: str) -> str | None:
    """The label's casing style, or ``None`` when it has none (one word, no
    letters, or a shape not in the five)."""
    text = " ".join(_unwrap(label).split())
    if not text:
        return None
    if " " not in text:
        for style, rx in ((STYLE_KEBAB, _KEBAB), (STYLE_SNAKE, _SNAKE), (STYLE_CAMEL, _CAMEL)):
            if rx.match(text):
                return style
        return None
    first = text.split(" ", 1)[0]
    if not any(c.isalpha() for c in first):
        return None
    if first[0].isupper():
        return STYLE_TITLE
    if first[0].islower():
        return STYLE_LOWER
    return None


def duplicate_labels(nodes: Iterable[tuple[str, str, str]]) -> list[tuple[str, list[str]]]:
    """``(label key, [cell ids])`` for each label used by 2+ nodes under one parent."""
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for cid, label, parent in nodes:
        key = normalise_label(label)
        if key:
            groups[(parent, key)].append(cid)
    return sorted((key, sorted(ids)) for (_p, key), ids in groups.items() if len(ids) > 1)


def mixed_casing(nodes: Sequence[tuple[str, str, str]]) -> tuple[str, list[str]] | None:
    """``(dominant style, sorted ids of nodes in another style)``, or ``None``."""
    styled = [(cid, casing_style(label)) for cid, label, _p in nodes]
    counts = Counter(s for _c, s in styled if s)
    if len(counts) < 2:
        return None
    dominant = sorted(counts, key=lambda s: (-counts[s], s))[0]
    return dominant, sorted(cid for cid, s in styled if s and s != dominant)
