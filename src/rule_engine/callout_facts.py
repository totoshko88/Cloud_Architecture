"""Callout text checks and the companion ``facts:`` block (1.24.0, FB-126, FB-131).

Pure functions behind three lint rules; the linter supplies the callout cells and the
companion frontmatter.

* ``callout-duplicates-flow``: :func:`duplicates_flow` finds a callout that restates a Flow step.
* ``callout-anchor-distance``: :func:`box_gap` is the distance between a callout and its anchor.
* ``fact-unsourced``: :func:`unsourced_claims` finds dated or quantified claims in a callout that
  no row of the companion ``facts:`` block backs with a source URL and an as-of date.

The ``facts:`` block is a list of ``{text, source, as_of}`` mappings::

    facts:
      - text: "Failover completes in under 60 s"
        source: https://docs.example.com/failover
        as_of: 2026-10-01

shortcut: a claim is backed when a fact's text contains the claim words verbatim (case and
spacing aside); no fuzzy match, no URL fetch. Upgrade when authors paraphrase their sources.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

__all__ = [
    "ANCHOR_MAX_GAP",
    "DUPLICATE_MIN_JACCARD",
    "Fact",
    "box_gap",
    "duplicates_flow",
    "parse_facts_block",
    "unsourced_claims",
]

#: A callout whose token set overlaps a Flow line at least this much restates it.
DUPLICATE_MIN_JACCARD = 0.8
#: A text needs at least this many tokens to be compared (two shared words are a coincidence).
_MIN_TOKENS = 3
#: About three icon pitches, in model pixels.
ANCHOR_MAX_GAP = 240.0

_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "then",
        "this",
        "to",
        "with",
    ]
)
_TOKEN_RE = re.compile(r"[a-z]+")
_MONTHS = (
    "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|"
    "july|august|september|october|november|december"
)
#: Claim shapes, longest first. A bare number, a CIDR or a count ("3 AZs") never matches.
#: shortcut: a year is 2000-2039, so a port such as 2049 is not read as one; widen when 2040 nears.
_CLAIM_RES = (
    re.compile(rf"\bsince\s+(?:(?:{_MONTHS})\.?\s+)?20[0-3]\d\b", re.IGNORECASE),
    re.compile(
        r"(?:\btypically|\bup\s+to|\bunder|[<>≤≥])\s*\d+(?:\.\d+)?\s*(?:ms|min|s|%)(?![\w%])",
        re.IGNORECASE,
    ),
    re.compile(r"(?<![\w.:/-])20[0-3]\d(?![\w:/%]|\.\d)"),
)
_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)


@dataclass(frozen=True)
class Fact:
    """One sourced claim: its text, the source URL and the date it was true."""

    text: str
    source: str
    as_of: str


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _tokens(text: str) -> frozenset[str]:
    return frozenset(w for w in _TOKEN_RE.findall(text.casefold()) if w not in _STOP)


def duplicates_flow(callout: str, flow_lines: Sequence[str]) -> list[int]:
    """Indexes of the Flow lines the callout restates (token Jaccard >= 0.8).

    The whole callout and each of its lines are compared with each Flow line. Digits and stop
    words are dropped first, so "3. Orders are queued" and "Orders queued" match. A text with
    fewer than three tokens is never compared."""
    texts = [callout, *callout.splitlines()]
    sets = [t for t in (_tokens(x) for x in texts) if len(t) >= _MIN_TOKENS]
    hits: list[int] = []
    for i, line in enumerate(flow_lines):
        flow = _tokens(line)
        if len(flow) < _MIN_TOKENS:
            continue
        if any(len(s & flow) / len(s | flow) >= DUPLICATE_MIN_JACCARD for s in sets):
            hits.append(i)
    return hits


def box_gap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    """Distance between two ``(x, y, w, h)`` boxes (0 when they touch or overlap)."""
    dx = max(a[0] - (b[0] + b[2]), b[0] - (a[0] + a[2]), 0.0)
    dy = max(a[1] - (b[1] + b[3]), b[1] - (a[1] + a[3]), 0.0)
    return float((dx * dx + dy * dy) ** 0.5)


def _iso(value: object) -> str:
    if isinstance(value, date):
        return value.isoformat()
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def parse_facts_block(fm: Mapping[str, object] | None) -> tuple[tuple[Fact, ...], tuple[str, ...]]:
    """Read the companion ``facts:`` block as ``(facts, errors)``.

    A row needs a non-empty ``text``, an ``http(s)`` ``source`` and an ISO ``as_of`` date; a row
    that lacks one is dropped with an error ``fact-<n>:<what>`` (``n`` from 1). No block gives
    ``((), ())``."""
    block = fm.get("facts") if fm else None
    if block is None:
        return (), ()
    if not isinstance(block, list):
        return (), ("facts-not-a-list",)
    facts: list[Fact] = []
    errors: list[str] = []
    for n, row in enumerate(block, 1):
        if not isinstance(row, Mapping):
            errors.append(f"fact-{n}:not-a-mapping")
            continue
        text = " ".join(str(row.get("text") or "").split())
        source = str(row.get("source") or "").strip()
        as_of = _iso(row.get("as_of"))
        bad = [
            name
            for name, ok in (
                ("text", bool(text)),
                ("source", bool(_URL_RE.match(source))),
                ("as_of", bool(as_of)),
            )
            if not ok
        ]
        if bad:
            errors.append(f"fact-{n}:bad-{'+'.join(bad)}")
            continue
        facts.append(Fact(text, source, as_of))
    return tuple(facts), tuple(errors)


def _claims(text: str) -> list[str]:
    """The claim phrases in ``text``, in order, overlapping matches merged to the first."""
    spans: list[tuple[int, int]] = []
    for rx in _CLAIM_RES:
        for m in rx.finditer(text):
            if not any(m.start() < e and s < m.end() for s, e in spans):
                spans.append((m.start(), m.end()))
    return [text[s:e] for s, e in sorted(spans)]


def unsourced_claims(callout: str, facts: Sequence[Fact]) -> list[str]:
    """Claims in ``callout`` that no fact backs, as casefolded phrases in text order."""
    backing = [_norm(f.text) for f in facts]
    out: list[str] = []
    for claim in _claims(callout):
        key = _norm(claim)
        if key not in out and not any(key in text for text in backing):
            out.append(key)
    return out
