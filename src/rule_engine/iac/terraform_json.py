"""Static Terraform JSON parser: plan / state JSON text -> :class:`IacGraph`.

Three document shapes are read, detected by their keys:

- a plan (``terraform show -json <planfile>``): ``planned_values.root_module``
  with its ``child_modules``, ``resource_changes`` and the ``configuration`` tree
  whose expression ``references`` give the edges;
- a state as shown by ``terraform show -json`` (``values.root_module``);
- a raw state file (``terraform.tfstate``, format version 4): ``resources`` with
  their ``instances`` and ``dependencies``.

The text goes through ``json.loads`` only: no terraform binary, no provider, no
module download, no network. Attribute values are read in memory for two
purposes only, never written: matching the known link attributes (``vpc_id``,
``subnet_id``, ``target_group_arn`` ...) against other resources' ``id`` /
``arn``, and a digest computed after the attributes Terraform marks sensitive and
the secret-named keys are dropped. Literal ``tags`` are the one copied attribute,
redacted.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rule_engine import secret_safety
from rule_engine.iac.cloudformation import load_json_document, read_template
from rule_engine.iac.limits import IngestError, Limits
from rule_engine.iac.model import Diagnostic, IacGraph, IacResource
from rule_engine.normalizer import compute_config_digest

#: Attributes whose string value (or list of strings) names another resource by
#: its ``id``, ``arn``, DNS name or bucket domain name.
LINK_KEYS = frozenset(
    [
        "vpc_id",
        "subnet_id",
        "subnet_ids",
        "subnets",
        "security_groups",
        "security_group_ids",
        "vpc_security_group_ids",
        "target_group_arn",
        "target_group_arns",
        "load_balancer_arn",
        "listener_arn",
        "target_id",
        "db_subnet_group_name",
        "subnet_group_name",
        "cluster_identifier",
        "replication_group_id",
        "function_name",
        "event_source_arn",
        "file_system_id",
        "web_acl_arn",
        "web_acl_id",
        "resource_arn",
        "domain_name",
    ]
)
#: Attributes a link value is matched against.
_INDEX_KEYS = ("id", "arn", "dns_name", "bucket_regional_domain_name", "bucket_domain_name")
#: Reference prefixes that never name a resource (inputs, locals, iteration, data).
_NOT_A_RESOURCE = ("var.", "local.", "each.", "count.", "path.", "terraform.", "self.", "data.")
_REF_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)\.([A-Za-z_][A-Za-z0-9_-]*)(\[[^\]]*\])?")
_MAX_ADDRESS = 512


@dataclass(frozen=True)
class _Instance:
    """One resource instance as read, before references are resolved."""

    address: str
    #: Module instance path (``""`` for the root, else ``module.a[0].module.b``).
    module: str
    native_type: str
    name: str
    values: Mapping[str, Any]
    #: Attribute names Terraform marks sensitive (top level), dropped from the digest.
    sensitive: tuple[str, ...]
    #: Absolute dependency addresses (raw state only).
    deps: tuple[str, ...] = ()


# --------------------------------------------------------------------------- #
# Addresses
# --------------------------------------------------------------------------- #


def strip_indexes(address: str) -> str:
    """``module.a[0].aws_x.b["k"]`` -> ``module.a.aws_x.b`` (quoted keys may hold ``]``)."""
    out: list[str] = []
    depth, quoted, escaped = 0, False, False
    for ch in address:
        if depth:
            if quoted:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    quoted = False
            elif ch == '"':
                quoted = True
            elif ch == "]":
                depth = 0
            continue
        if ch == "[":
            depth = 1
        else:
            out.append(ch)
    return "".join(out)


def index_suffix(index: Any) -> str:
    """Terraform's address suffix for a ``count`` / ``for_each`` key (``""`` for none)."""
    if index is None:
        return ""
    if isinstance(index, bool) or not isinstance(index, int | str):
        raise IngestError(f"unsupported instance index {index!r}")
    if isinstance(index, int):
        return f"[{index}]"
    return "[" + json.dumps(index, ensure_ascii=False) + "]"


def _check_address(address: Any) -> str:
    if not isinstance(address, str) or not address or len(address) > _MAX_ADDRESS:
        raise IngestError(f"resource address {address!r} is empty, not a string or too long")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in address):
        raise IngestError(f"resource address {address!r} has control characters")
    return address


def _local_name(inst: _Instance) -> str:
    return f"{inst.native_type}.{inst.name}"


# --------------------------------------------------------------------------- #
# Values (in memory only)
# --------------------------------------------------------------------------- #


def _sensitive_keys(marks: Any) -> tuple[str, ...]:
    """Top-level attribute names a plan's ``sensitive_values`` marks (any truthy mark)."""
    if not isinstance(marks, dict):
        return ()
    return tuple(sorted(str(k) for k, v in marks.items() if v not in (False, None, {}, [])))


def _state_sensitive_keys(paths: Any) -> tuple[str, ...]:
    """Top-level attribute names from a state's ``sensitive_attributes`` paths."""
    names: list[str] = []
    for path in paths if isinstance(paths, list) else []:
        step = path[0] if isinstance(path, list) and path else None
        if isinstance(step, dict) and isinstance(step.get("value"), str):
            names.append(step["value"])
    return tuple(sorted(set(names)))


def _digest(inst: _Instance) -> str:
    kept = {k: v for k, v in inst.values.items() if k not in inst.sensitive}
    return compute_config_digest(kept)


def _tags(inst: _Instance) -> tuple[tuple[str, str], ...]:
    raw = inst.values.get("tags")
    if "tags" in inst.sensitive or not isinstance(raw, dict):
        return ()
    # A secret-shaped tag value (an inline ``password=``, a JWT ...) is dropped
    # rather than aborting the run; a secret-named tag key is redacted below.
    pairs = {
        str(k): v
        for k, v in raw.items()
        if isinstance(v, str) and secret_safety.value_secret_kind(v) is None
    }
    redacted = secret_safety.redact(pairs)
    return tuple(sorted((str(k), str(v)) for k, v in redacted.items()))


def _link_values(values: Mapping[str, Any], sensitive: tuple[str, ...]) -> list[str]:
    """String values under :data:`LINK_KEYS` anywhere in ``values`` (sensitive keys skipped)."""
    found: list[str] = []
    stack: list[Any] = [{k: v for k, v in values.items() if k not in sensitive}]
    while stack:
        obj = stack.pop()
        if isinstance(obj, dict):
            for key, val in obj.items():
                if key in LINK_KEYS and not secret_safety.is_credential_key(str(key)):
                    found.extend(v for v in (val if isinstance(val, list) else [val]) if v)
                if isinstance(val, dict | list):
                    stack.append(val)
        elif isinstance(obj, list):
            stack.extend(obj)
    return sorted({v for v in found if isinstance(v, str)})


# --------------------------------------------------------------------------- #
# Plan / shown state: planned_values / values tree
# --------------------------------------------------------------------------- #


def _module_resources(root: Any) -> Iterator[tuple[str, dict[str, Any]]]:
    """``(module address, resource entry)`` for every resource in a values module tree."""
    stack: list[Any] = [root]
    while stack:
        module = stack.pop()
        if not isinstance(module, dict):
            raise IngestError("a module in the values tree is not a mapping")
        address = module.get("address", "")
        for entry in module.get("resources") or []:
            if not isinstance(entry, dict):
                raise IngestError("a resource in the values tree is not a mapping")
            yield str(address), entry
        children = module.get("child_modules") or []
        if not isinstance(children, list):
            raise IngestError("child_modules is not a list")
        stack.extend(children)


def _values_instance(module: str, entry: dict[str, Any]) -> _Instance:
    address = _check_address(entry.get("address"))
    rtype, name = entry.get("type"), entry.get("name")
    if not isinstance(rtype, str) or not isinstance(name, str):
        raise IngestError(f"resource {address!r} has no string type/name")
    values = entry.get("values")
    return _Instance(
        address=address,
        module=module,
        native_type=rtype,
        name=name,
        values=values if isinstance(values, dict) else {},
        sensitive=_sensitive_keys(entry.get("sensitive_values")),
    )


def _values_tree(root: Any) -> tuple[list[_Instance], list[Diagnostic]]:
    found: list[_Instance] = []
    notes: list[Diagnostic] = []
    for module, entry in _module_resources(root):
        if entry.get("mode", "managed") == "data":
            notes.append(_data_note(str(entry.get("address", "")), entry.get("type")))
            continue
        found.append(_values_instance(module, entry))
    return found, notes


def _data_note(address: str, rtype: Any) -> Diagnostic:
    return Diagnostic(address, str(rtype or ""), "data-source", "read-only lookup; never a node")


def _module_of(address: str, local: str) -> str:
    """Module instance path of a full ``address`` whose last two segments are ``local``."""
    head = address[: len(address) - len(local)] if address.endswith(local) else ""
    return head[:-1] if head.endswith(".") else ""


def _change_instances(changes: Any, known: set[str]) -> tuple[list[_Instance], list[Diagnostic]]:
    """Instances only ``resource_changes`` knows of: a planned delete is a note, others drawn."""
    found: list[_Instance] = []
    notes: list[Diagnostic] = []
    for rc in changes if isinstance(changes, list) else []:
        if not isinstance(rc, dict) or rc.get("deposed") or rc.get("address") in known:
            continue
        address = _check_address(rc.get("address"))
        raw_change = rc.get("change")
        change: dict[str, Any] = raw_change if isinstance(raw_change, dict) else {}
        actions = change.get("actions") or []
        if rc.get("mode") == "data":
            continue
        if actions == ["delete"]:
            notes.append(
                Diagnostic(
                    address, str(rc.get("type", "")), "planned-delete", "removed by the plan"
                )
            )
            continue
        entry = {
            "address": address,
            "type": rc.get("type"),
            "name": rc.get("name"),
            "values": change.get("after"),
            "sensitive_values": change.get("after_sensitive"),
        }
        local = f"{rc.get('type')}.{rc.get('name')}"
        module = str(rc.get("module_address") or _module_of(strip_indexes(address), local))
        found.append(_values_instance(module, entry))
    return found, notes


# --------------------------------------------------------------------------- #
# Plan: configuration references
# --------------------------------------------------------------------------- #


def _expression_refs(expressions: Any) -> list[str]:
    refs: list[str] = []
    stack = [expressions]
    while stack:
        obj = stack.pop()
        if isinstance(obj, dict):
            for key, val in obj.items():
                if key == "references" and isinstance(val, list):
                    refs.extend(v for v in val if isinstance(v, str))
                else:
                    stack.append(val)
        elif isinstance(obj, list):
            stack.extend(obj)
    return refs


def configuration_refs(config: Any) -> dict[str, list[str]]:
    """``{module path (no indexes) + "." + type.name: references}`` from ``configuration``."""
    out: dict[str, list[str]] = {}
    root = config.get("root_module") if isinstance(config, dict) else None
    stack: list[tuple[str, Any]] = [("", root)]
    while stack:
        prefix, module = stack.pop()
        if not isinstance(module, dict):
            continue
        for res in module.get("resources") or []:
            if isinstance(res, dict) and res.get("mode", "managed") == "managed":
                key = f"{res.get('type')}.{res.get('name')}"
                out[f"{prefix}{key}"] = _expression_refs(res.get("expressions"))
        calls = module.get("module_calls")
        for name, call in sorted(calls.items()) if isinstance(calls, dict) else []:
            if isinstance(call, dict):
                stack.append((f"{prefix}module.{name}.", call.get("module")))
    return out


# --------------------------------------------------------------------------- #
# Raw state (format version 4)
# --------------------------------------------------------------------------- #


def _state_instances(doc: dict[str, Any]) -> tuple[list[_Instance], list[Diagnostic]]:
    if doc.get("version") != 4:
        raise IngestError(f"state format version {doc.get('version')!r} is not supported (4)")
    found: list[_Instance] = []
    notes: list[Diagnostic] = []
    resources = doc.get("resources")
    if not isinstance(resources, list):
        raise IngestError("state 'resources' is not a list")
    for res in resources:
        if not isinstance(res, dict) or not isinstance(res.get("instances", []), list):
            raise IngestError("a state resource is not a mapping with an instances list")
        rtype, name, module = res.get("type"), res.get("name"), str(res.get("module") or "")
        if not isinstance(rtype, str) or not isinstance(name, str):
            raise IngestError("a state resource has no string type/name")
        base = f"{module + '.' if module else ''}{rtype}.{name}"
        if res.get("mode") == "data":
            notes.append(_data_note(base, rtype))
            continue
        for inst in res.get("instances", []):
            if not isinstance(inst, dict):
                raise IngestError(f"an instance of {base!r} is not a mapping")
            attrs = inst.get("attributes")
            deps = inst.get("dependencies") or []
            found.append(
                _Instance(
                    address=_check_address(base + index_suffix(inst.get("index_key"))),
                    module=module,
                    native_type=rtype,
                    name=name,
                    values=attrs if isinstance(attrs, dict) else {},
                    sensitive=_state_sensitive_keys(inst.get("sensitive_attributes")),
                    deps=tuple(sorted(str(d) for d in deps if isinstance(d, str))),
                )
            )
    return found, notes


# --------------------------------------------------------------------------- #
# Reference resolution
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _Index:
    """Lookups over every managed instance of one document."""

    #: (module instance path, ``type.name``) -> instance addresses.
    local: dict[tuple[str, str], list[str]]
    #: module path without indexes + ``type.name`` -> instance addresses.
    absolute: dict[str, list[str]]
    #: an ``id`` / ``arn`` / DNS value -> the one instance that carries it.
    by_value: dict[str, str]


def _build_index(instances: list[_Instance]) -> _Index:
    local: dict[tuple[str, str], list[str]] = {}
    absolute: dict[str, list[str]] = {}
    owners: dict[str, list[str]] = {}
    for inst in instances:
        local.setdefault((inst.module, _local_name(inst)), []).append(inst.address)
        absolute.setdefault(strip_indexes(inst.address), []).append(inst.address)
        for key in _INDEX_KEYS:
            val = inst.values.get(key)
            if isinstance(val, str) and val and key not in inst.sensitive:
                owners.setdefault(val, []).append(inst.address)
    unique = {v: sorted(set(a))[0] for v, a in owners.items() if len(set(a)) == 1}
    return _Index(local, absolute, unique)


def _resolve_reference(ref: str, inst: _Instance, index: _Index) -> tuple[str, list[str], str]:
    """``(type.name, instances, why-not)`` for one configuration reference.

    An indexed reference (``aws_subnet.a[1]``) names only that instance when it
    exists. A reference that names no resource gives ``("", [], reason)``; inputs,
    locals, iteration values and data sources give an empty reason (not a note).
    """
    if ref.startswith(_NOT_A_RESOURCE):
        return "", [], ""
    if ref.startswith("module."):
        return "", [], "module output is not followed"
    m = _REF_RE.match(ref)
    if m is None:
        return "", [], "not a resource reference"
    local = f"{m[1]}.{m[2]}"
    targets = index.local.get((inst.module, local), [])
    if not targets:
        return "", [], "no such resource"
    if m[3]:
        wanted = f"{inst.module + '.' if inst.module else ''}{local}{m[3]}"
        return local, [t for t in targets if t == wanted], ""
    return local, list(targets), ""


def _config_targets(
    inst: _Instance, refs: list[str], index: _Index
) -> tuple[set[str], dict[str, str]]:
    """Referenced instances; per ``type.name`` the indexed references win over the bare one."""
    bare: dict[str, list[str]] = {}
    indexed: dict[str, list[str]] = {}
    unresolved: dict[str, str] = {}
    for ref in refs:
        local, targets, why = _resolve_reference(ref, inst, index)
        if why:
            head = ref.split("[", 1)[0]
            unresolved.setdefault(".".join(head.split(".")[:2]), why)
        elif local:
            m = _REF_RE.match(ref)
            (indexed if m is not None and m[3] else bare).setdefault(local, []).extend(targets)
    found: set[str] = set()
    for local, targets in sorted(bare.items()):
        found.update(indexed.get(local) or targets)
    for targets in indexed.values():
        found.update(targets)
    return found, unresolved


def _resolve_dependency(dep: str, inst: _Instance, index: _Index) -> list[str]:
    """Instances an absolute state dependency names (the same module instance first)."""
    targets = index.absolute.get(strip_indexes(dep), [])
    local = dep.rsplit(".", 2)
    same = index.local.get((inst.module, ".".join(local[-2:])), [])
    return [t for t in targets if t in same] or list(targets)


def _refs_and_notes(
    inst: _Instance, config_refs: Mapping[str, list[str]], index: _Index
) -> tuple[tuple[str, ...], list[Diagnostic]]:
    refs, unresolved = _config_targets(
        inst, config_refs.get(strip_indexes(inst.address), []), index
    )
    for dep in inst.deps:
        refs.update(_resolve_dependency(dep, inst, index))
    for value in _link_values(inst.values, inst.sensitive):
        target = index.by_value.get(value)
        if target is not None:
            refs.add(target)
    refs.discard(inst.address)
    notes = [
        Diagnostic(inst.address, inst.native_type, "unresolved-reference", f"{ref} ({why})")
        for ref, why in sorted(unresolved.items())
    ]
    return tuple(sorted(refs)), notes


# --------------------------------------------------------------------------- #
# Documents
# --------------------------------------------------------------------------- #


def document_kind(doc: Any) -> str:
    """``plan``, ``state-show`` or ``state``; raise for anything else."""
    if not isinstance(doc, dict):
        raise IngestError("document is not a JSON object")
    if any(k in doc for k in ("planned_values", "resource_changes", "configuration")):
        return "plan"
    if "values" in doc and "format_version" in doc:
        return "state-show"
    if "resources" in doc and "version" in doc:
        return "state"
    if "resource" in doc:
        raise IngestError(
            "Terraform HCL JSON (*.tf.json): pass it with a .tf.json file name or a directory"
        )
    raise IngestError("not a Terraform plan or state JSON document")


def graph_from_document(doc: Any) -> tuple[list[IacResource], list[Diagnostic]]:
    """Resources (sorted by address) and notes of one parsed plan or state document."""
    kind = document_kind(doc)
    config_refs: dict[str, list[str]] = {}
    if kind == "state":
        instances, notes = _state_instances(doc)
    else:
        tree = doc.get("planned_values" if kind == "plan" else "values")
        root = tree.get("root_module") if isinstance(tree, dict) else None
        instances, notes = _values_tree(root) if root is not None else ([], [])
        if kind == "plan":
            known = {i.address for i in instances}
            extra, extra_notes = _change_instances(doc.get("resource_changes"), known)
            instances += extra
            notes += extra_notes
            config_refs = configuration_refs(doc.get("configuration"))
    seen: set[str] = set()
    for inst in instances:
        if inst.address in seen:
            raise IngestError(f"resource address {inst.address!r} appears twice")
        seen.add(inst.address)
    index = _build_index(instances)
    resources: list[IacResource] = []
    for inst in sorted(instances, key=lambda i: i.address):
        refs, ref_notes = _refs_and_notes(inst, config_refs, index)
        notes.extend(ref_notes)
        resources.append(
            IacResource(
                address=inst.address,
                native_type=inst.native_type,
                tags=_tags(inst),
                config_digest=_digest(inst),
                conditional=False,
                refs=refs,
            )
        )
    return resources, notes


def parse_files(paths: list[Path], limits: Limits) -> IacGraph:
    """Parse documents (sorted by path) into one graph; a repeated address is an error."""
    resources: list[IacResource] = []
    notes: list[Diagnostic] = []
    owner: dict[str, str] = {}
    for path in sorted(paths, key=lambda p: p.as_posix()):
        doc = load_json_document(read_template(path, limits), limits)
        try:
            found, file_notes = graph_from_document(doc)
        except IngestError as exc:
            raise IngestError(f"{path.name}: {exc}") from exc
        for res in found:
            if res.address in owner:
                raise IngestError(
                    f"address {res.address!r} is declared in {owner[res.address]} and {path.name}"
                )
            owner[res.address] = path.name
            if len(owner) > limits.max_resources:
                raise IngestError(f"more than {limits.max_resources} resources in total")
        resources.extend(found)
        notes.extend(file_notes)
    resources.sort(key=lambda r: r.address)
    notes.sort(key=lambda d: (d.address, d.reason, d.detail))
    return IacGraph(resources=tuple(resources), notes=tuple(notes))
