"""Service vocabulary (1.23.0, FB-112, FB-124).

``mappings/service-aliases.yaml`` names, per group of diagram roles, the words a caption or a
Flow step uses for a service ("Amazon S3", "Blob Storage", "ALB"). Two lint rules read it:

* ``caption-icon-match``: :func:`caption_roles` maps a node caption to the roles it names, so the
  rule can compare them with the roles the node's icon stands for.
* ``step-target-drawn``: :func:`step_terms` finds the service names a Flow step mentions, so the
  rule can check that the diagram draws a node of that kind.

The table never changes what a builder draws. The names of an entry are the hand list plus, unless
``derive: false``, the ``query`` strings of the entry's head role in ``roles.yaml``.

shortcut: only the bundled files are read; a ``mappings/local`` overlay is not merged. Upgrade
when a workspace needs its own aliases.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from rule_engine.constants import resolve_bundled_dir

__all__ = [
    "ALIASES_FILE",
    "ServiceTerm",
    "caption_roles",
    "caption_stem",
    "service_terms",
    "step_terms",
]

ALIASES_FILE = "service-aliases.yaml"

#: ``roles.yaml`` keys that hold a service name. ``gcp_category`` is a category icon, not a name.
_QUERY_PROVIDERS = ("aws", "azure", "gcp", "oci")

_TAG_RE = re.compile(r"<[^>]*>")
_BREAK_RE = re.compile(r"<\s*(?:br|/p|/div)\s*/?\s*>|\n", re.IGNORECASE)
_PAREN_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_NON_WORD_RE = re.compile(r"[^0-9a-z]+")
#: An instance suffix after the service name: ``az1``, ``1a``, ``2``, ``b``.
_INSTANCE_RE = re.compile(r"^(?:az[0-9a-z]?|[0-9]+[a-z]?|[a-z])$")


@dataclass(frozen=True)
class ServiceTerm:
    """One service name: its words, the roles whose icon may draw it, and whether Flow prose uses it."""

    name: str
    roles: frozenset[str]
    step: bool


@dataclass(frozen=True)
class _Vocabulary:
    vendor_prefixes: frozenset[str]
    qualifiers: frozenset[str]
    #: normalised name words -> (roles, step flag), singular and as written
    names: dict[str, tuple[frozenset[str], bool]]


def _words(text: str, drop: frozenset[str]) -> tuple[str, ...]:
    """Casefolded alphanumeric words of ``text`` (parentheses removed), ``drop`` words left out."""
    flat = _PAREN_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", text))).casefold()
    return tuple(w for w in _NON_WORD_RE.sub(" ", flat).split() if w not in drop)


def _singular(words: tuple[str, ...]) -> tuple[str, ...]:
    if words and len(words[-1]) > 3 and words[-1].endswith("s") and not words[-1].endswith("ss"):
        return (*words[:-1], words[-1][:-1])
    return words


def _plural(words: tuple[str, ...]) -> tuple[str, ...]:
    if words and not words[-1].endswith("s"):
        return (*words[:-1], words[-1] + "s")
    return words


@lru_cache(maxsize=2)
def _load(path: Path, roles_path: Path) -> _Vocabulary:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    role_rows = (yaml.safe_load(roles_path.read_text(encoding="utf-8")) or {}).get("roles") or {}
    prefixes = frozenset(str(p).casefold() for p in data.get("vendor_prefixes") or ())
    qualifiers = frozenset(str(q).casefold() for q in data.get("qualifiers") or ())
    names: dict[str, tuple[frozenset[str], bool]] = {}

    def add(raw: str, roles: frozenset[str], step: bool) -> None:
        words = _words(raw, prefixes)
        if not words:
            return
        key = " ".join(words)
        old_roles, old_step = names.get(key, (frozenset(), False))
        names[key] = (old_roles | roles, old_step or step)

    for entry in data.get("aliases") or ():
        roles = frozenset(str(r) for r in entry["roles"])
        step = bool(entry.get("step", True))
        for name in entry.get("names") or ():
            add(str(name), roles, step)
        if entry.get("derive", True):
            head = role_rows.get(str(entry["roles"][0])) or {}
            for provider in _QUERY_PROVIDERS:
                query = head.get(provider)
                if isinstance(query, str):
                    add(query, roles, step)
    return _Vocabulary(prefixes, qualifiers, names)


def _vocabulary() -> _Vocabulary:
    mappings = resolve_bundled_dir("mappings")
    return _load(mappings / ALIASES_FILE, mappings / "roles.yaml")


def service_terms() -> tuple[ServiceTerm, ...]:
    """Every name in the vocabulary, as written (vendor prefix removed), sorted."""
    vocab = _vocabulary()
    return tuple(ServiceTerm(n, r, s) for n, (r, s) in sorted(vocab.names.items()))


def _line_roles(line: str, vocab: _Vocabulary) -> frozenset[str]:
    words = _words(line, vocab.vendor_prefixes)
    if not words:
        return frozenset()
    # Instance suffixes and qualifier words go; the first word always stays ("s3", "ec2").
    trimmed = (words[0], *(w for w in words[1:] if w not in vocab.qualifiers))
    trimmed = (trimmed[0], *(w for w in trimmed[1:] if not _INSTANCE_RE.match(w)))
    stripped = tuple(w for w in words if w not in vocab.qualifiers)
    found: set[str] = set()
    for variant in (words, trimmed, stripped):
        for form in (variant, _singular(variant), _plural(variant)):
            hit = vocab.names.get(" ".join(form))
            if hit is not None:
                found |= hit[0]
    return frozenset(found)


def caption_roles(label: str) -> frozenset[str]:
    """The roles a node caption names, or an empty set when it names no known service.

    A caption is judged line by line and only when the whole line (after the vendor prefix,
    parentheses, instance suffixes and qualifier words) is one service name, so a custom caption
    ("Orders API", "ECS on Fargate") maps to nothing."""
    vocab = _vocabulary()
    found: set[str] = set()
    for line in _BREAK_RE.split(label or ""):
        found |= _line_roles(line, vocab)
    return frozenset(found)


def step_terms(text: str, prose_only: bool = True) -> tuple[tuple[str, frozenset[str]], ...]:
    """``(name, roles)`` for each service name ``text`` mentions, longest names first.

    Whole words only; a longer name hides the shorter names inside it ("load balancer" hides
    "balancer"). With ``prose_only`` (a Flow step) only names whose entry allows Flow prose
    (``step``, default true) count; a node caption is read with ``prose_only=False``."""
    vocab = _vocabulary()
    words = " " + " ".join(_words(text, vocab.vendor_prefixes)) + " "
    found: dict[str, frozenset[str]] = {}
    for name in sorted(vocab.names, key=lambda n: (-len(n), n)):
        roles, step = vocab.names[name]
        if prose_only and not step:
            continue
        for needle in (f" {name} ", f" {' '.join(_plural(tuple(name.split())))} "):
            if needle in words:
                words = words.replace(needle, " ")
                found.setdefault(name, roles)
    return tuple(sorted(found.items()))


def caption_stem(label: str) -> str:
    """The service part of a caption: vendor prefix, parentheses and instance suffixes
    (``az1``, ``2``, ``1a``) removed, casefolded. ``"ALB-az1"`` and ``"ALB az2"`` share the stem
    ``"alb"``; ``"ALB primary"`` keeps ``"alb primary"``."""
    vocab = _vocabulary()
    words = _words(" ".join(_BREAK_RE.split(label or "")), vocab.vendor_prefixes)
    if not words:
        return ""
    return " ".join((words[0], *(w for w in words[1:] if not _INSTANCE_RE.match(w))))
