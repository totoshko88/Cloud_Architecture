"""Static Terraform configuration reader: ``*.tf`` / ``*.tf.json`` -> :class:`IacGraph`.

The configuration is read as data, one root module, nothing evaluated:

- ``*.tf`` text goes through the optional ``python-hcl2`` package (imported only
  when a ``.tf`` file is read; ``*.tf.json`` needs no extra, it is plain JSON);
- no ``terraform`` binary, no provider, no module download, no network, no
  function evaluation. A ``module`` block is a note: its source is never read or
  fetched. A variable, local, function call or interpolation stays an unresolved
  expression: it is never evaluated or guessed;
- ``count`` is expanded only when it is an integer literal and ``for_each`` only
  when it is an object literal without interpolated keys (the same addresses
  Terraform writes: ``aws_subnet.s[0]``, ``aws_s3_bucket.b["logs"]``). Anything
  else is one node at the bare address plus a note;
- edges come from the references in attribute expressions, resolved by the same
  code as the plan JSON reader (:mod:`rule_engine.iac.terraform_json`). ``depends_on``,
  ``count`` / ``for_each`` expressions, ``lifecycle``, ``provisioner`` and
  ``connection`` give no edge, as in a plan's ``configuration`` expressions.

Attribute values are read in memory only to hash them (secret-named keys dropped)
and to copy literal ``tags`` (redacted). ``variable`` defaults, ``locals``,
``output`` values, ``provider`` blocks and ``*.tfvars`` are never read into the
output, and ``*.tfvars`` files are never opened.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rule_engine import secret_safety
from rule_engine.iac.cloudformation import load_json_document, read_template
from rule_engine.iac.limits import IngestError, Limits
from rule_engine.iac.model import Diagnostic, IacGraph, IacResource
from rule_engine.iac.terraform_json import (
    _build_index,
    _check_address,
    _config_targets,
    _data_note,
    _Instance,
    index_suffix,
)
from rule_engine.normalizer import compute_config_digest

#: Message when ``python-hcl2`` is not installed.
MISSING_EXTRA = (
    "reading Terraform .tf files needs the optional package python-hcl2; install it with "
    "pip install 'rule-engine[iac-hcl]' (or pip install 'python-hcl2>=8.2,<9'). "
    "*.tf.json and plan / state JSON need no extra"
)

_HCL_SUFFIXES = (".tf", ".tf.json")
_VARIABLE_SUFFIXES = (".tfvars", ".tfvars.json")
#: Attributes that are meta-arguments or ordering, not data references.
_NO_REF_KEYS = frozenset(
    ["count", "for_each", "depends_on", "lifecycle", "provisioner", "connection", "provider"]
)
#: Reference heads that never name a resource.
_NOT_A_RESOURCE_HEAD = frozenset(
    ["var", "local", "each", "count", "path", "terraform", "self", "data"]
)
_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
#: A literal string index (``q["orders"]``) is rewritten to single quotes before string
#: literals are stripped, so it survives as part of the reference.
_KEY_INDEX = re.compile(r'\[\s*"([^"\\$]*)"\s*\]')
_CANDIDATE = re.compile(
    r"(?<![\w.\-])([A-Za-z_][A-Za-z0-9_-]*)\.([A-Za-z_][A-Za-z0-9_-]*)(\[\d+\]|\['[^']*'\])?"
)
_FOR_VAR = re.compile(r"\bfor\s+([A-Za-z_]\w*)(?:\s*,\s*([A-Za-z_]\w*))?\s+in\b")


# --------------------------------------------------------------------------- #
# Input selection
# --------------------------------------------------------------------------- #


def is_hcl_input(path: Path) -> bool:
    """True for a directory, a ``.tf`` / ``.tf.json`` file or a variable file."""
    name = path.name
    return path.is_dir() or name.endswith(_HCL_SUFFIXES + _VARIABLE_SUFFIXES)


def collect_files(paths: Iterable[Path]) -> tuple[list[Path], list[Diagnostic]]:
    """Configuration files (sorted by path) and notes for what was skipped.

    A directory contributes its own ``*.tf`` and ``*.tf.json`` files, in sorted
    order and without recursion, so ``.terraform/`` (downloaded modules and
    providers) and every other subdirectory are never read. Symbolic links are
    skipped in a directory and refused when named. ``*.tfvars`` files are never
    read: they hold variable values, which are not needed and often secret.
    """
    files: dict[str, Path] = {}
    notes: list[Diagnostic] = []
    for path in paths:
        if path.is_dir() and not path.is_symlink():
            for child in sorted(path.iterdir(), key=lambda p: p.name):
                if not child.name.endswith(_HCL_SUFFIXES):
                    continue
                if child.is_symlink() or not child.is_file():
                    notes.append(Diagnostic(child.name, "", "skipped-file", "not a regular file"))
                    continue
                files[child.as_posix()] = child
        elif path.name.endswith(_VARIABLE_SUFFIXES):
            raise IngestError(f"{path}: variable files are never read; pass the .tf files")
        else:
            files[path.as_posix()] = path
    if not files:
        raise IngestError("no .tf or .tf.json file found in the input")
    return [files[k] for k in sorted(files)], notes


# --------------------------------------------------------------------------- #
# Parsing into declarations
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _Decl:
    rtype: str
    name: str
    body: dict[str, Any]


@dataclass(frozen=True)
class _Config:
    resources: tuple[_Decl, ...]
    data: tuple[tuple[str, str], ...]
    modules: tuple[str, ...]


def _unquote(label: Any) -> str:
    text = str(label)
    return text[1:-1] if len(text) >= 2 and text[0] == text[-1] == '"' else text


def _check_budget(doc: Any, limits: Limits, name: str) -> None:
    """Depth and node budgets of the parsed document (a parser cannot be trusted to bound it)."""
    nodes = 0
    stack: list[tuple[Any, int]] = [(doc, 1)]
    while stack:
        obj, depth = stack.pop()
        nodes += 1
        if depth > limits.max_depth or nodes > limits.max_nodes:
            raise IngestError(
                f"{name}: nesting deeper than {limits.max_depth} or more than "
                f"{limits.max_nodes} nodes"
            )
        if isinstance(obj, dict):
            stack.extend((v, depth + 1) for v in obj.values())
        elif isinstance(obj, list):
            stack.extend((v, depth + 1) for v in obj)


def _entries(value: Any, what: str) -> list[tuple[str, Any]]:
    """``(label, body)`` pairs of one block kind, whether a list of single-key maps or a map."""
    found: list[tuple[str, Any]] = []
    for item in value if isinstance(value, list) else [value]:
        if not isinstance(item, dict):
            raise IngestError(f"unexpected structure under '{what}'")
        found.extend((_unquote(k), v) for k, v in item.items() if k != "__is_block__")
    return found


def _bodies(value: Any) -> list[dict[str, Any]]:
    items = value if isinstance(value, list) else [value]
    if not all(isinstance(v, dict) for v in items):
        raise IngestError("a resource body is not a block")
    return items


def _config_from_document(doc: Any) -> _Config:
    """Resources, data sources and module calls of one parsed ``.tf`` / ``.tf.json`` document."""
    if not isinstance(doc, dict):
        raise IngestError("the configuration is not a mapping")
    resources: list[_Decl] = []
    for rtype, names in _entries(doc.get("resource", []), "resource"):
        for name, body in _entries(names, f"resource.{rtype}"):
            resources.extend(_Decl(rtype, name, b) for b in _bodies(body))
    data: list[tuple[str, str]] = []
    for rtype, names in _entries(doc.get("data", []), "data"):
        data.extend((rtype, name) for name, _ in _entries(names, f"data.{rtype}"))
    modules = [name for name, _ in _entries(doc.get("module", []), "module")]
    return _Config(tuple(resources), tuple(data), tuple(modules))


def _hclify(value: Any) -> Any:
    """Give a ``*.tf.json`` value the shape python-hcl2 gives: quoted literals, ``${..}`` expressions."""
    if isinstance(value, str):
        if value.startswith("${") and value.endswith("}") and value.count("${") == 1:
            return value
        return f'"{value}"'
    if isinstance(value, dict):
        return {k: _hclify(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_hclify(v) for v in value]
    return value


def _load_hcl2() -> Any:
    try:
        import hcl2
    except ImportError as exc:
        raise IngestError(MISSING_EXTRA) from exc
    return hcl2


def _parse_hcl(hcl2: Any, text: str, name: str) -> Any:
    try:
        return hcl2.loads(text)
    except RecursionError as exc:
        raise IngestError(f"{name}: nesting too deep") from exc
    except Exception as exc:  # the parser raises its own (lark) error types
        line, col = getattr(exc, "line", None), getattr(exc, "column", None)
        where = f" at line {line}, column {col}" if isinstance(line, int) else ""
        # The parser's message quotes source text, which may hold a secret: not echoed.
        raise IngestError(f"{name}: not valid HCL{where}") from exc


def parse_config_files(files: list[Path], limits: Limits) -> list[tuple[str, _Config]]:
    """Parse each file (already sorted) into a configuration; ``.tf`` needs python-hcl2."""
    hcl2: Any = None
    out: list[tuple[str, _Config]] = []
    for path in files:
        text = read_template(path, limits)
        if path.name.endswith(".tf.json"):
            doc = _hclify(load_json_document(text, limits))
        else:
            hcl2 = hcl2 or _load_hcl2()
            doc = _parse_hcl(hcl2, text, path.name)
            _check_budget(doc, limits, path.name)
        try:
            out.append((path.name, _config_from_document(doc)))
        except IngestError as exc:
            raise IngestError(f"{path.name}: {exc}") from exc
    return out


# --------------------------------------------------------------------------- #
# Values (in memory only)
# --------------------------------------------------------------------------- #


def _literal(raw: Any) -> str | None:
    """The text of a quoted string with no interpolation, else ``None``."""
    if isinstance(raw, str) and len(raw) >= 2 and raw[0] == raw[-1] == '"' and "${" not in raw:
        return raw[1:-1]
    return None


def _clean(value: Any) -> Any:
    """Unquote literals; an expression or interpolation keeps its ``${..}`` text."""
    if isinstance(value, str):
        if len(value) >= 2 and value[0] == value[-1] == '"':
            return value[1:-1]
        return value
    if isinstance(value, dict):
        return {_unquote(k): _clean(v) for k, v in value.items() if k != "__is_block__"}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _tags(body: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    raw = body.get("tags")
    if not isinstance(raw, dict):
        return ()
    pairs: dict[str, str] = {}
    for key, val in raw.items():
        text = _literal(val)
        if text is not None and secret_safety.value_secret_kind(text) is None:
            pairs[_unquote(key)] = text
    redacted = secret_safety.redact(pairs)
    return tuple(sorted((str(k), str(v)) for k, v in redacted.items()))


def _digest(body: dict[str, Any]) -> str:
    return compute_config_digest(_clean({k: v for k, v in body.items() if k != "tags_all"}))


# --------------------------------------------------------------------------- #
# Instances: count / for_each
# --------------------------------------------------------------------------- #


def _suffixes(decl: _Decl, address: str, limits: Limits) -> tuple[list[str], list[Diagnostic]]:
    """Address suffixes of the instances a declaration stands for, plus notes."""
    body = decl.body
    count, for_each = body.get("count"), body.get("for_each")
    if count is not None and for_each is not None:
        raise IngestError(f"{address}: count and for_each are both set")
    if count is not None:
        if isinstance(count, int) and not isinstance(count, bool):
            if count > limits.max_resources:
                raise IngestError(f"{address}: count {count} exceeds --max-resources")
            if count < 1:
                return [], [Diagnostic(address, decl.rtype, "count-zero", "no instance declared")]
            return [index_suffix(i) for i in range(count)], []
        return [""], [
            Diagnostic(address, decl.rtype, "count-unexpanded", "count is not a literal number")
        ]
    if for_each is not None:
        if isinstance(for_each, dict):
            keys = [_unquote(k) for k in for_each if k != "__is_block__"]
            if all("${" not in k for k in keys):
                return [index_suffix(k) for k in sorted(set(keys))], []
        return [""], [
            Diagnostic(
                address, decl.rtype, "for-each-unexpanded", "for_each is not an object literal"
            )
        ]
    return [""], []


# --------------------------------------------------------------------------- #
# References
# --------------------------------------------------------------------------- #


def _walk_strings(name: str, value: Any, iterators: list[str]) -> Iterable[str]:
    """Every string under ``value`` (iteration names of ``dynamic`` blocks go to ``iterators``)."""
    stack: list[tuple[str, Any]] = [(name, value)]
    while stack:
        key, obj = stack.pop()
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "__is_block__":
                    continue
                if key == "dynamic":
                    iterators.append(_unquote(k))
                if k == "iterator" and isinstance(v, str):
                    iterators.append(v)
                stack.append((str(k), v))
        elif isinstance(obj, list):
            stack.extend((key, v) for v in obj)
        elif isinstance(obj, str):
            yield obj


def _expression_text(raw: str) -> str:
    """The part of one value that is an expression, string literals reduced to their interpolations."""
    raw = _KEY_INDEX.sub(lambda m: f"['{m[1]}']", raw)
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        if "${" not in raw:
            return ""
        raw = " ".join(raw[1:-1].split("${")[1:])
    return _STRING.sub(lambda m: " " + " ".join(m[1].split("${")[1:]) + " ", raw)


def body_references(body: dict[str, Any]) -> list[str]:
    """``type.name`` / ``type.name[N]`` / ``module.name`` references in the attribute expressions."""
    iterators: list[str] = []
    texts = [
        _expression_text(s)
        for key, value in sorted(body.items())
        if key not in _NO_REF_KEYS and key != "__is_block__"
        for s in _walk_strings(key, value, iterators)
    ]
    local_names = set(iterators)
    for text in texts:
        for m in _FOR_VAR.finditer(text):
            local_names.update(g for g in m.groups() if g)
    refs: set[str] = set()
    for text in texts:
        for m in _CANDIDATE.finditer(text):
            head = m[1]
            if head in _NOT_A_RESOURCE_HEAD or head in local_names:
                continue
            if head == "module" or "_" in head:
                refs.add(f"{head}.{m[2]}{(m[3] or '').replace(chr(39), chr(34))}")
    return sorted(refs)


# --------------------------------------------------------------------------- #
# Graph
# --------------------------------------------------------------------------- #


def graph_from_configs(
    configs: list[tuple[str, _Config]], limits: Limits
) -> tuple[list[IacResource], list[Diagnostic]]:
    """Resources (sorted by address) and notes of the parsed files of one root module."""
    notes: list[Diagnostic] = []
    instances: list[_Instance] = []
    refs_of: dict[str, list[str]] = {}
    digests: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {}
    owner: dict[str, str] = {}
    declared: dict[str, str] = {}
    for file_name, cfg in configs:
        for decl in cfg.resources:
            local = f"{decl.rtype}.{decl.name}"
            if local in declared:
                raise IngestError(f"{local!r} is declared in {declared[local]} and {file_name}")
            declared[local] = file_name
            suffixes, sfx_notes = _suffixes(decl, local, limits)
            notes.extend(sfx_notes)
            refs_of[local] = body_references(decl.body)
            summary = (_digest(decl.body), _tags(decl.body))
            for suffix in suffixes:
                address = _check_address(local + suffix)
                owner[address] = file_name
                if len(owner) > limits.max_resources:
                    raise IngestError(f"more than {limits.max_resources} resources in total")
                digests[address] = summary
                instances.append(_Instance(address, "", decl.rtype, decl.name, {}, ()))
        notes.extend(_data_note(f"data.{t}.{n}", t) for t, n in cfg.data)
        notes.extend(
            Diagnostic(
                f"module.{name}",
                "",
                "module-not-expanded",
                "module source is not read or fetched; its resources are not drawn",
            )
            for name in cfg.modules
        )
    index = _build_index(instances)
    resources: list[IacResource] = []
    for inst in sorted(instances, key=lambda i: i.address):
        found, unresolved = _config_targets(inst, refs_of[_local_of(inst)], index)
        found.discard(inst.address)
        notes.extend(
            Diagnostic(inst.address, inst.native_type, "unresolved-reference", f"{ref} ({why})")
            for ref, why in sorted(unresolved.items())
        )
        digest, tags = digests[inst.address]
        resources.append(
            IacResource(
                address=inst.address,
                native_type=inst.native_type,
                tags=tags,
                config_digest=digest,
                conditional=False,
                refs=tuple(sorted(found)),
            )
        )
    return resources, notes


def _local_of(inst: _Instance) -> str:
    return f"{inst.native_type}.{inst.name}"


def parse_paths(paths: list[Path], limits: Limits) -> IacGraph:
    """Parse ``.tf`` / ``.tf.json`` files and directories into one graph (one root module)."""
    files, notes = collect_files(paths)
    configs = parse_config_files(files, limits)
    resources, more = graph_from_configs(configs, limits)
    resources.sort(key=lambda r: r.address)
    notes = notes + more
    notes.sort(key=lambda d: (d.address, d.reason, d.detail))
    return IacGraph(resources=tuple(resources), notes=tuple(notes))
