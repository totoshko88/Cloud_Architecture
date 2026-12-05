"""SARIF 2.1.0 rendering of ``rule-engine-lint`` results (``--format sarif``).

Pure functions: the output depends only on the lint results, the ruleset text
and the workspace root, never on the clock, the host or dict ordering.

Mapping (see ``docs`` / ``diagram-lint.md``):

* ``rule`` -> ``ruleId`` and ``rules[].id`` (the stable rule code);
* ``CRITICAL``/``ERROR`` -> ``error``, ``WARNING`` -> ``warning``,
  ``INFO`` -> ``note``;
* ``file`` -> ``artifactLocation.uri``: a workspace-relative POSIX path;
* ``offenders`` -> ``logicalLocations`` (cell ids), except ``line:<n>``
  offenders (``secret-safety``), which become ``region.startLine``.

``partialFingerprints`` is omitted: no finding carries a value that is stable
across edits of the diagram, and a made-up one would mislead de-duplication.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from . import __version__
from .linter import RULE_SPECS
from .ruleset import _iter_section_rows, _rule_name

SARIF_VERSION = "2.1.0"
SARIF_SCHEMA_URI = "https://json.schemastore.org/sarif-2.1.0.json"
TOOL_NAME = "rule-engine-lint"

_LEVELS = {
    "CRITICAL": "error",
    "ERROR": "error",
    "WARNING": "warning",
    "INFO": "note",
    "NOTE": "note",
}
_LINE_RE = re.compile(r"^line:(\d+)$")
_MD_RE = re.compile(r"[`*]")
_MAX_DESC = 160
_SENTENCE_RE = re.compile(r"(?<=[.;:])\s")


def sarif_level(severity: object) -> str:
    """Map a lint severity to a SARIF ``level`` (unknown -> ``warning``)."""
    return _LEVELS.get(str(severity).upper(), "warning")


def relative_uri(path: str, workspace_root: str) -> str:
    """Workspace-relative POSIX path; never absolute, never a drive letter.

    A path outside the workspace root keeps only its file name.
    """
    p = Path(path)
    if PureWindowsPath(path).is_absolute() and not p.is_absolute():
        return PureWindowsPath(path).name
    if p.is_absolute():
        try:
            rel = p.resolve().relative_to(Path(workspace_root).resolve())
            return rel.as_posix()
        except ValueError:
            return PureWindowsPath(path).name or PurePosixPath(path).name
    parts = [x for x in PureWindowsPath(path).parts if x not in (".", "")]
    if ".." in parts:
        return parts[-1]
    return PurePosixPath(*parts).as_posix() if parts else path


def rule_descriptions(ruleset_text: str) -> dict[str, str]:
    """First sentence of each rule's ``Condition`` cell in ``diagram-lint.md``."""
    out: dict[str, str] = {}
    for cells in _iter_section_rows(ruleset_text, "Lint Rules"):
        name = _rule_name(cells[0]) if len(cells) >= 2 else None
        if name is None:
            continue
        text = _MD_RE.sub("", cells[1]).strip()
        first = _SENTENCE_RE.split(text, maxsplit=1)[0].strip()
        if len(first) > _MAX_DESC:
            first = first[:_MAX_DESC].rsplit(" ", 1)[0].rstrip(" ,.;:") + "..."
        out[name] = first or name
    return out


def _rule_entries(seen: Iterable[str], descriptions: Mapping[str, str]) -> list[dict[str, Any]]:
    ids = sorted(set(RULE_SPECS) | set(seen))
    entries = []
    for rid in ids:
        spec = RULE_SPECS.get(rid)
        level = sarif_level(spec.default.value) if spec else "warning"
        entries.append(
            {
                "id": rid,
                "name": rid,
                "shortDescription": {"text": descriptions.get(rid, rid)},
                "defaultConfiguration": {"level": level},
            }
        )
    return entries


def _location(uri: str, offenders: Sequence[str], label: str) -> dict[str, Any]:
    physical: dict[str, Any] = {"artifactLocation": {"uri": uri, "uriBaseId": "%SRCROOT%"}}
    logical: list[dict[str, Any]] = []
    for off in offenders:
        m = _LINE_RE.match(off)
        if m and "region" not in physical:
            physical["region"] = {"startLine": int(m.group(1))}
        elif not m:
            logical.append({"name": off, "kind": "member"})
    loc: dict[str, Any] = {"physicalLocation": physical}
    if logical:
        loc["logicalLocations"] = logical
    return loc


def build_sarif(
    results: Sequence[Mapping[str, Any]], ruleset_text: str, workspace_root: str
) -> dict[str, Any]:
    """Build the SARIF log for the ``--format json`` result records."""
    descriptions = rule_descriptions(ruleset_text)
    seen = {str(f.get("rule", "")) for r in results for f in r.get("findings") or ()}
    rules = _rule_entries(seen - {""}, descriptions)
    index = {r["id"]: i for i, r in enumerate(rules)}

    sarif_results: list[dict[str, Any]] = []
    for rec in results:
        uri = relative_uri(str(rec.get("file", "")), workspace_root)
        label = str(rec.get("label") or "")
        for f in rec.get("findings") or ():
            rid = str(f.get("rule", ""))
            offenders = [str(o) for o in f.get("offenders") or ()]
            reason = str(f.get("reason", ""))
            item: dict[str, Any] = {
                "ruleId": rid,
                "ruleIndex": index[rid],
                "level": sarif_level(f.get("severity")),
                "message": {"text": reason or rid},
                "locations": [_location(uri, offenders, label)],
            }
            if "#" in label:
                item["properties"] = {"page": label.split("#", 1)[1]}
            sarif_results.append(item)

    sarif_results.sort(
        key=lambda r: (
            r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"],
            r.get("properties", {}).get("page", ""),
            r["ruleId"],
            r["level"],
            [x["name"] for x in r["locations"][0].get("logicalLocations", [])],
            r["locations"][0]["physicalLocation"].get("region", {}).get("startLine", 0),
            r["message"]["text"],
        )
    )
    return {
        "$schema": SARIF_SCHEMA_URI,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": TOOL_NAME,
                        "version": __version__,
                        "rules": rules,
                    }
                },
                "results": sarif_results,
            }
        ],
    }


def dumps(log: Mapping[str, Any]) -> str:
    """Deterministic serialisation (sorted keys, 2-space indent)."""
    return json.dumps(log, indent=2, sort_keys=True)
