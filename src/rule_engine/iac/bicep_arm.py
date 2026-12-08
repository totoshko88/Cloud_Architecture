"""Static ARM template reader: compiled Bicep (``bicep build``) -> :class:`IacGraph`.

Input is the JSON ARM template ``bicep build`` writes, in either shape: the
symbolic-name form (``languageVersion`` 2.0, ``resources`` is an object) or the
classic one (``resources`` is an array, children nested under ``resources``).
The text goes through ``json.loads`` only: no ``bicep`` binary, no network, no
code execution and **no template-function evaluation**.

What is read, in memory, for edges only:

- ``dependsOn`` entries and the ``parent`` property;
- ``resourceId('Type', 'name', ...)`` calls whose arguments are all string
  literals, and ``reference`` / ``resourceInfo`` / ``list*`` calls whose first
  argument is a literal symbolic name.

Anything else (``concat``, ``variables``, ``parameters``, a computed name) is not
evaluated and not guessed: it becomes an ``unresolved-reference`` note whose
detail is a fixed phrase, never template text. Parameters are never read, so a
``secureString`` default cannot reach any output; properties are only hashed
after secret-named keys and values that mention a secure parameter are dropped.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rule_engine import secret_safety
from rule_engine.iac.cloudformation import load_json_document, read_template
from rule_engine.iac.limits import IngestError, Limits
from rule_engine.iac.model import Diagnostic, IacGraph, IacResource
from rule_engine.normalizer import compute_config_digest

_DEPLOYMENTS = "microsoft.resources/deployments"
_SUBNETS = "Microsoft.Network/virtualNetworks/subnets"
_VNETS = "microsoft.network/virtualnetworks"
_MAX_ADDRESS = 512
_MAX_EXPR = 10_000
_MAX_NESTING = 8
_TYPE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*\.[A-Za-z0-9.]*/[A-Za-z0-9/._-]+$")
_LITERAL_RE = re.compile(r"^'((?:[^']|'')*)'$")
_HOLE_RE = re.compile(r"\{(\d+)\}")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PARAM_NAME_RE = re.compile(
    r"^\[\s*(?:parameters|variables)\(\s*'([A-Za-z0-9_.-]{1,64})'\s*\)\s*\]$"
)
_SECURE_TYPES = ("securestring", "secureobject")
#: Extra key fragments dropped from the digest on top of the shared secret rule.
_EXTRA_SECRET_KEYS = ("connectionstring", "sas", "sastoken", "sasuri")
_BICEP_SUFFIXES = (".bicep", ".bicepparam")


# --------------------------------------------------------------------------- #
# Expressions (scanned, never evaluated)
# --------------------------------------------------------------------------- #


def _skip_string(text: str, start: int) -> int:
    """Index after the single-quoted string that starts at ``start`` (``''`` escapes)."""
    i = start + 1
    while i < len(text):
        if text[i] == "'":
            if text[i + 1 : i + 2] == "'":
                i += 2
                continue
            return i + 1
        i += 1
    return len(text)


def _split_args(text: str, start: int) -> list[str]:
    """Top-level comma-separated arguments of the call whose ``(`` ends at ``start``."""
    args: list[str] = []
    depth, begin, i = 0, start, start
    while i < len(text):
        ch = text[i]
        if ch == "'":
            i = _skip_string(text, i)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                args.append(text[begin:i].strip())
                return [a for a in args if a]
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(text[begin:i].strip())
            begin = i + 1
        i += 1
    return [a for a in args + [text[begin:].strip()] if a]


def expression_calls(expr: str) -> list[tuple[str, list[str]]]:
    """Every function call in an ARM expression string as ``(name, raw argument texts)``.

    Nested calls are reported too (``reference(resourceId(...))`` gives both).
    A string that is not an expression (no leading ``[``, or an escaped ``[[``)
    has none.
    """
    if not expr.startswith("[") or expr.startswith("[[") or len(expr) > _MAX_EXPR:
        return []
    calls: list[tuple[str, list[str]]] = []
    i = 0
    while i < len(expr):
        if expr[i] == "'":
            i = _skip_string(expr, i)
            continue
        m = _IDENT_RE.match(expr, i)
        if m is None:
            i += 1
            continue
        j = m.end()
        while j < len(expr) and expr[j] == " ":
            j += 1
        if expr[j : j + 1] == "(":
            calls.append((m.group(0), _split_args(expr, j + 1)))
        i = m.end()
    return calls


def _literal(arg: str) -> str | None:
    m = _LITERAL_RE.match(arg)
    return m.group(1).replace("''", "'") if m else None


def static_text(expr: str) -> str | None:
    """The text of ``[concat('a', 'b')]`` / ``[format('{0}/{1}', 'a', 'b')]`` over string
    literals only (how ``bicep build`` writes a child resource name); ``None`` otherwise.

    This is literal substitution, not template evaluation: any other function, a
    nested call or a non-literal argument gives ``None``.
    """
    calls = expression_calls(expr)
    if len(calls) != 1 or not expr.rstrip().endswith(")]"):
        return None
    name, args = calls[0]
    if not expr[1:].lstrip().lower().startswith(name.lower() + "("):
        return None
    lits = [_literal(a) for a in args]
    if not lits or any(v is None for v in lits):
        return None
    texts = [str(v) for v in lits]
    if name.lower() == "concat":
        return "".join(texts)
    if name.lower() != "format":
        return None
    holes = [int(m) for m in _HOLE_RE.findall(texts[0])]
    if any(h + 1 >= len(texts) for h in holes):
        return None
    return _HOLE_RE.sub(lambda m: texts[int(m.group(1)) + 1], texts[0])


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #


@dataclass
class _Raw:
    address: str
    native_type: str
    body: dict[str, Any]
    #: Lower-case ARM type before any ``:kind`` refinement.
    arm_type: str
    symbol: str = ""
    #: Literal full name, lower-case ("" when the name is an expression).
    full_name: str = ""
    parent: str = ""
    nested: dict[str, Any] | None = None


@dataclass
class _Scope:
    """Lookups over the resources of one template (nested templates have their own)."""

    by_symbol: dict[str, str] = field(default_factory=dict)
    by_type_name: dict[tuple[str, str], str] = field(default_factory=dict)
    by_name: dict[str, list[str]] = field(default_factory=dict)
    by_address: dict[str, str] = field(default_factory=dict)
    #: Symbols and addresses that are known but never drawn (existing, expanded
    #: deployments): a reference to them is silent, not an unresolved note.
    silent: dict[str, bool] = field(default_factory=dict)


@dataclass
class _Ctx:
    limits: Limits
    canon: dict[str, str]
    kinds: dict[tuple[str, str], str]
    resources: list[IacResource] = field(default_factory=list)
    notes: dict[Diagnostic, bool] = field(default_factory=dict)
    seen: dict[str, int] = field(default_factory=dict)
    expr_counter: dict[str, int] = field(default_factory=dict)

    def note(self, address: str, native_type: str, reason: str, detail: str) -> None:
        self.notes[Diagnostic(address, native_type, reason, detail)] = True


def _check_text(value: str, what: str) -> str:
    if not value or len(value) > _MAX_ADDRESS or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise IngestError(f"{what} {value!r} is empty, too long or has control characters")
    return value


def _is_expression(text: str) -> bool:
    return text.startswith("[") and not text.startswith("[[")


def _refine(arm_type: str, body: dict[str, Any], ctx: _Ctx) -> str:
    """Canonical spelling of the type, refined by ``kind`` when the table has such a row."""
    low = arm_type.lower()
    kind = body.get("kind")
    if isinstance(kind, str):
        for token in kind.lower().split(","):
            hit = ctx.kinds.get((low, token.strip()))
            if hit is not None:
                return hit
    return ctx.canon.get(low, arm_type)


def _type_of(body: dict[str, Any]) -> str:
    raw = body.get("type")
    if not isinstance(raw, str) or not raw:
        raise IngestError("a resource has no string type")
    return raw.split("@", 1)[0]


def _name_token(body: dict[str, Any], short: str, ctx: _Ctx) -> tuple[str, str]:
    """``(address token, literal lower-case name or "")`` for a resource name."""
    name = body.get("name")
    if isinstance(name, str) and name and not _is_expression(name):
        return _check_text(name, "resource name"), name.lower()
    static = static_text(name) if isinstance(name, str) else None
    if static:
        return _check_text(static, "resource name"), static.lower()
    if isinstance(name, str):
        m = _PARAM_NAME_RE.match(name)
        if m:
            return m.group(1), ""
    ctx.expr_counter[short] = ctx.expr_counter.get(short, 0) + 1
    return f"expr{ctx.expr_counter[short]}", ""


def _unique(address: str, native: str, ctx: _Ctx) -> str:
    n = ctx.seen.get(address, 0) + 1
    ctx.seen[address] = n
    if n == 1:
        return address
    unique = f"{address}#{n}"
    ctx.note(unique, native, "duplicate-id", "same id declared more than once; suffix added")
    return unique


def _short(arm_type: str) -> str:
    return arm_type.split("/", 1)[1] if "/" in arm_type else arm_type


def _make_raw(
    body: dict[str, Any], symbol: str, prefix: str, parent: _Raw | None, ctx: _Ctx
) -> _Raw:
    arm_type = _type_of(body)
    first = arm_type.split("/", 1)[0]
    if parent is not None and "." not in first:  # a nested child's type is relative
        arm_type = f"{parent.arm_type}/{arm_type}"
    token, lit = _name_token(body, _short(arm_type), ctx)
    full = ""
    if lit:
        full = lit if parent is None else (f"{parent.full_name}/{lit}" if parent.full_name else "")
    native = _refine(arm_type, body, ctx)
    if symbol:
        address = prefix + symbol
    elif parent is not None:
        tail = arm_type[len(parent.arm_type) + 1 :]
        address = f"{parent.address}/{tail}/{token}"
    else:
        address = f"{prefix}{_short(arm_type)}/{token}"
    address = _unique(_check_text(address, "resource id"), native, ctx)
    return _Raw(
        address=address,
        native_type=native,
        body=body,
        arm_type=arm_type,
        symbol=symbol,
        full_name=full,
        parent=parent.address if parent is not None else "",
    )


def _items(template: dict[str, Any]) -> list[tuple[str, Any]]:
    raw = template.get("resources")
    if raw is None:
        return []
    if isinstance(raw, dict):
        return [(str(k), raw[k]) for k in sorted(raw, key=str)]
    if isinstance(raw, list):
        return [("", b) for b in raw]
    raise IngestError("'resources' is neither an object nor an array")


def _inline_subnets(raw: _Raw, ctx: _Ctx) -> Iterator[_Raw]:
    """Subnets declared inline in a virtual network's ``properties.subnets`` (literal names only)."""
    props = raw.body.get("properties")
    subnets = props.get("subnets") if isinstance(props, dict) else None
    for sub in subnets if isinstance(subnets, list) else []:
        name = sub.get("name") if isinstance(sub, dict) else None
        if not isinstance(name, str) or not name or _is_expression(name):
            continue
        body = {"type": "subnets", "name": name, "properties": sub.get("properties", {})}
        child = _make_raw(body, "", "", raw, ctx)
        yield child


def _add(
    body: Any,
    symbol: str,
    prefix: str,
    parent: _Raw | None,
    ctx: _Ctx,
    out: list[_Raw],
    scope: _Scope,
) -> None:
    if not isinstance(body, dict):
        raise IngestError("a resource is not an object")
    raw = _make_raw(body, symbol, prefix, parent, ctx)
    if body.get("existing") is True:
        ctx.note(raw.address, raw.native_type, "existing-resource", "referenced, not deployed here")
        scope.silent[raw.address] = True
        if symbol:
            scope.silent[symbol] = True
        return
    if raw.arm_type.lower() == _DEPLOYMENTS:
        props = body.get("properties")
        template = props.get("template") if isinstance(props, dict) else None
        if isinstance(template, dict):
            raw.nested = template
            ctx.note(
                raw.address,
                raw.native_type,
                "nested-deployment",
                "inline template expanded; parameter values are not followed",
            )
            scope.silent[raw.address] = True
            if symbol:
                scope.silent[symbol] = True
        else:
            ctx.note(
                raw.address,
                raw.native_type,
                "linked-template",
                "templateLink is recorded, never fetched",
            )
    out.append(raw)
    if raw.arm_type.lower() == _VNETS:
        out.extend(_inline_subnets(raw, ctx))
    children = body.get("resources")
    for child in children if isinstance(children, list) else []:
        _add(child, "", prefix, raw, ctx, out, scope)


# --------------------------------------------------------------------------- #
# References
# --------------------------------------------------------------------------- #


def _build_scope(raws: list[_Raw], scope: _Scope) -> None:
    for raw in raws:
        scope.by_address[raw.address] = raw.address
        if raw.symbol:
            scope.by_symbol[raw.symbol] = raw.address
        if raw.full_name:
            scope.by_type_name[(raw.arm_type.lower(), raw.full_name)] = raw.address
            leaf = raw.full_name.rsplit("/", 1)[-1]
            scope.by_name.setdefault(leaf, []).append(raw.address)


def _strings(value: Any) -> Iterator[str]:
    stack: list[Any] = [value]
    while stack:
        obj = stack.pop()
        if isinstance(obj, str):
            yield obj
        elif isinstance(obj, dict):
            stack.extend(obj[k] for k in sorted(obj, key=str))
        elif isinstance(obj, list):
            stack.extend(obj)


def _resolve_call(name: str, args: list[str], scope: _Scope) -> tuple[str | None, str]:
    """``(address, why-not)`` for one call: both empty means nothing to say."""
    low = name.lower()
    if low == "resourceid":
        lits = [_literal(a) for a in args]
        idx = next((i for i, v in enumerate(lits) if v and _TYPE_RE.match(v)), None)
        if idx is None:
            return None, "resourceId with non-literal arguments"
        if idx > 0:
            return None, "resourceId names a resource in another scope"
        names = lits[1:]
        if not names or any(n is None for n in names):
            return None, "resourceId with non-literal arguments"
        key = (str(lits[0]).lower(), "/".join(str(n) for n in names).lower())
        hit = scope.by_type_name.get(key)
        return (hit, "") if hit else (None, f"resourceId of {lits[0]} matches no resource here")
    if low in ("reference", "resourceinfo") or low.startswith("list"):
        first = args[0] if args else ""
        if first.lower().startswith("resourceid("):
            return None, ""  # the nested resourceId call is judged on its own
        sym = _literal(first)
        if sym is not None and sym in scope.by_symbol:
            return scope.by_symbol[sym], ""
        if sym is not None and scope.silent.get(sym):
            return None, ""
        return None, f"{name} with an argument that is not a known symbolic name"
    return None, ""


def _resolve_literal(entry: str, scope: _Scope) -> tuple[str | None, str]:
    """A ``dependsOn`` / ``parent`` string that is not an expression."""
    if entry in scope.by_symbol:
        return scope.by_symbol[entry], ""
    if scope.silent.get(entry):
        return None, ""
    hits = scope.by_name.get(entry.lower(), [])
    if len(hits) == 1:
        return hits[0], ""
    if entry in scope.by_address:
        return entry, ""
    return None, "dependsOn entry matches no single resource in this template"


def _refs(raw: _Raw, scope: _Scope, ctx: _Ctx) -> tuple[str, ...]:
    found: dict[str, bool] = {}
    why: dict[str, bool] = {}

    def add(addr: str | None, reason: str) -> None:
        if addr is not None and addr != raw.address:
            found[addr] = True
        if reason:
            why[reason] = True

    if raw.parent:
        add(raw.parent, "")
    entries = raw.body.get("dependsOn")
    scanned: list[str] = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, str) and not _is_expression(entry):
            add(*_resolve_literal(entry, scope))
        elif isinstance(entry, str):
            scanned.append(entry)
    parent = raw.body.get("parent")
    if isinstance(parent, str) and not _is_expression(parent):
        add(*_resolve_literal(parent, scope))
    rest = {k: v for k, v in raw.body.items() if k not in ("resources", "dependsOn", "parent")}
    for text in [*scanned, *_strings(rest)]:
        for name, args in expression_calls(text):
            add(*_resolve_call(name, args, scope))
    for reason in sorted(why):
        ctx.note(raw.address, raw.native_type, "unresolved-reference", reason)
    return tuple(sorted(found))


# --------------------------------------------------------------------------- #
# Resources
# --------------------------------------------------------------------------- #


def _secure_params(template: dict[str, Any]) -> tuple[str, ...]:
    params = template.get("parameters")
    if not isinstance(params, dict):
        return ()
    return tuple(
        sorted(
            str(k)
            for k, v in params.items()
            if isinstance(v, dict) and str(v.get("type", "")).lower() in _SECURE_TYPES
        )
    )


def _is_secret_key(key: str) -> bool:
    low = key.lower().replace("_", "").replace("-", "")
    return secret_safety.is_credential_key(key) or any(low.endswith(s) for s in _EXTRA_SECRET_KEYS)


def _clean(value: Any, secure: tuple[str, ...]) -> Any:
    """``value`` without secret-named keys and values that mention a secure parameter."""
    if isinstance(value, dict):
        return {
            str(k): _clean(v, secure)
            for k, v in value.items()
            if not _is_secret_key(str(k)) and not _mentions(v, secure)
        }
    if isinstance(value, list):
        return [_clean(v, secure) for v in value if not _mentions(v, secure)]
    return value


def _mentions(value: Any, secure: tuple[str, ...]) -> bool:
    if not secure or not isinstance(value, str):
        return False
    return any(f"'{name}'" in value for name in secure) and "parameters(" in value


def _tags(body: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    raw = body.get("tags")
    if not isinstance(raw, dict):
        return ()
    pairs = {
        str(k): v
        for k, v in raw.items()
        if isinstance(v, str)
        and not _is_expression(v)
        and secret_safety.value_secret_kind(v) is None
    }
    redacted = secret_safety.redact(pairs)
    return tuple(sorted((str(k), str(v)) for k, v in redacted.items()))


def _digest(raw: _Raw, secure: tuple[str, ...]) -> str:
    body = raw.body
    kept = {
        "kind": body.get("kind"),
        "properties": _clean(body.get("properties", {}), secure),
        "sku": body.get("sku"),
    }
    return compute_config_digest(kept)


def _resource(raw: _Raw, scope: _Scope, secure: tuple[str, ...], ctx: _Ctx) -> IacResource:
    conditional = "condition" in raw.body
    if conditional:
        ctx.note(raw.address, raw.native_type, "conditional", "has a condition: may not exist")
    copy = raw.body.get("copy")
    if isinstance(copy, dict):
        ctx.note(
            raw.address,
            raw.native_type,
            "copy-loop",
            "copy block not expanded; one node stands for every instance",
        )
    return IacResource(
        address=raw.address,
        native_type=raw.native_type,
        tags=_tags(raw.body),
        config_digest=_digest(raw, secure),
        conditional=conditional,
        refs=_refs(raw, scope, ctx),
    )


def _template_scope(template: dict[str, Any], prefix: str, ctx: _Ctx, depth: int) -> None:
    if depth > _MAX_NESTING:
        raise IngestError(f"nested deployments go deeper than {_MAX_NESTING} levels")
    scope = _Scope()
    raws: list[_Raw] = []
    for symbol, body in _items(template):
        _add(body, symbol, prefix, None, ctx, raws, scope)
    if len(ctx.resources) + len(raws) > ctx.limits.max_resources:
        raise IngestError(f"more than {ctx.limits.max_resources} resources in total")
    _build_scope(raws, scope)
    secure = _secure_params(template)
    for raw in raws:
        if raw.nested is None:
            ctx.resources.append(_resource(raw, scope, secure, ctx))
    for raw in raws:
        if raw.nested is not None:
            _template_scope(raw.nested, raw.address + "/", ctx, depth + 1)


# --------------------------------------------------------------------------- #
# Documents
# --------------------------------------------------------------------------- #


def check_template(doc: Any) -> dict[str, Any]:
    """The document if it is an ARM deployment template; raise otherwise."""
    if not isinstance(doc, dict):
        raise IngestError("document is not a JSON object")
    schema = doc.get("$schema")
    if isinstance(schema, str) and "deploymentparameters" in schema.lower():
        raise IngestError("this is a parameters file, not a template")
    if "resources" not in doc or not (
        isinstance(schema, str)
        and "deploymenttemplate" in schema.lower()
        or "contentVersion" in doc
        or "languageVersion" in doc
    ):
        raise IngestError("not an ARM template (run `bicep build file.bicep` and ingest the JSON)")
    return doc


def graph_from_template(
    doc: Any, limits: Limits, known_types: Iterable[str] = ()
) -> tuple[list[IacResource], list[Diagnostic]]:
    """Resources (sorted by id) and notes of one parsed ARM template."""
    template = check_template(doc)
    canon: dict[str, str] = {}
    kinds: dict[tuple[str, str], str] = {}
    for key in known_types:
        base, _, kind = key.partition(":")
        if kind:
            kinds[(base.lower(), kind)] = key
        else:
            canon[key.lower()] = key
    ctx = _Ctx(limits=limits, canon=canon, kinds=kinds)
    _template_scope(template, "", ctx, 0)
    notes = sorted(ctx.notes, key=lambda d: (d.address, d.reason, d.detail))
    return sorted(ctx.resources, key=lambda r: r.address), notes


def _read_arm(path: Path, limits: Limits) -> Any:
    if path.suffix.lower() in _BICEP_SUFFIXES:
        raise IngestError(
            f"{path.name}: Bicep source is not read. Run `bicep build {path.name}` "
            "yourself and ingest the ARM JSON it writes (--from bicep)"
        )
    text = read_template(path, limits)
    if not text.lstrip().startswith(("{", "[")):
        raise IngestError(
            f"{path.name}: not JSON. If this is Bicep source, run `bicep build` first"
        )
    return load_json_document(text, limits)


def parse_files(paths: list[Path], limits: Limits, known_types: Iterable[str] = ()) -> IacGraph:
    """Parse ARM templates (sorted by path) into one graph; a repeated id is an error."""
    types = sorted(known_types)
    resources: list[IacResource] = []
    notes: list[Diagnostic] = []
    owner: dict[str, str] = {}
    for path in sorted(paths, key=lambda p: p.as_posix()):
        doc = _read_arm(path, limits)
        try:
            found, file_notes = graph_from_template(doc, limits, types)
        except IngestError as exc:
            raise IngestError(f"{path.name}: {exc}") from exc
        for res in found:
            if res.address in owner:
                raise IngestError(
                    f"id {res.address!r} is declared in {owner[res.address]} and {path.name}"
                )
            owner[res.address] = path.name
        resources.extend(found)
        notes.extend(file_notes)
    if len(resources) > limits.max_resources:
        raise IngestError(f"more than {limits.max_resources} resources in total")
    resources.sort(key=lambda r: r.address)
    notes.sort(key=lambda d: (d.address, d.reason, d.detail))
    return IacGraph(resources=tuple(resources), notes=tuple(notes))
