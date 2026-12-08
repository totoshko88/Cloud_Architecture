"""Static CloudFormation parser: YAML/JSON template text -> :class:`IacGraph`.

Pure parse of the given bytes: a ``SafeLoader`` subclass (never ``yaml.load``),
short-form tags mapped to their long form, size/depth/expansion budgets enforced
*before* the document is built, duplicate keys refused. Property values are not
copied anywhere: a resource keeps its logical id, type, literal tags, the
logical ids it references and a digest of its (secret-stripped) properties.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from rule_engine import secret_safety
from rule_engine.iac.limits import IngestError, Limits
from rule_engine.iac.model import Diagnostic, IacGraph, IacResource
from rule_engine.normalizer import compute_config_digest

#: Intrinsic short forms that map to ``Fn::<Name>`` (``Ref`` and ``Condition`` do not).
_FN_TAGS = frozenset(
    [
        "Sub",
        "Join",
        "Select",
        "FindInMap",
        "If",
        "ImportValue",
        "Equals",
        "Not",
        "And",
        "Or",
        "Base64",
        "Cidr",
        "Split",
        "GetAZs",
        "Transform",
        "Length",
        "ToJsonString",
        "GetAtt",
    ]
)
_LOGICAL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_SUB_RE = re.compile(r"\$\{([^}!][^}]*)\}")
_PSEUDO_PREFIX = "AWS::"

#: SAM (``Transform: AWS::Serverless-2016-10-31``) is read statically, never expanded.
SAM_TRANSFORM = "AWS::Serverless-2016-10-31"
_SAM_PREFIX = "AWS::Serverless::"
#: SAM event types whose literal ``Ref`` / ``GetAtt`` targets trigger the function
#: (the source runs *into* the function). ``Schedule``, ``CloudWatchEvent`` and
#: ``EventBridgeRule`` name no resource of the template, so they carry no edge.
_SAM_EVENT_SOURCES = frozenset(["Api", "HttpApi", "SQS", "SNS", "S3", "DynamoDB", "Kinesis"])
#: The event property that names the implicit API when it is left out.
_SAM_IMPLICIT_API = {"Api": "RestApiId", "HttpApi": "ApiId"}
_SAM_IMPLICIT_DETAIL = (
    "event has no literal RestApiId/ApiId: the implicit API SAM would create is not drawn"
)


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #


class _CfnLoader(yaml.SafeLoader):
    """SafeLoader that understands CloudFormation short-form tags."""

    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self.unknown_tags: list[str] = []

    def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _value in node.value:
            if isinstance(key_node, ScalarNode) and key_node.tag != "tag:yaml.org,2002:merge":
                if key_node.value in seen:
                    raise IngestError(
                        f"duplicate key {key_node.value!r} (line {key_node.start_mark.line + 1})"
                    )
                seen.add(key_node.value)
        return super().construct_mapping(node, deep)


def _construct_value(loader: _CfnLoader, node: Node) -> Any:
    if isinstance(node, ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, MappingNode):
        return loader.construct_mapping(node, deep=True)
    raise IngestError(f"unsupported YAML node {type(node).__name__}")


def _short_form(loader: _CfnLoader, suffix: str, node: Node) -> Any:
    value = _construct_value(loader, node)
    if suffix == "Ref":
        return {"Ref": value}
    if suffix == "Condition":
        return {"Condition": value}
    if suffix == "GetAtt":
        if isinstance(value, str):
            head, _, tail = value.partition(".")
            value = [head, tail]
        return {"Fn::GetAtt": value}
    if suffix in _FN_TAGS:
        return {f"Fn::{suffix}": value}
    loader.unknown_tags.append(suffix)
    return {f"Fn::Unknown:{suffix}": value}


_CfnLoader.add_multi_constructor("!", _short_form)


def _check_yaml_budget(root: Node | None, limits: Limits) -> None:
    """Count every visit of every node (an aliased node is visited each time it is
    reached) and the depth, before anything is constructed. A cyclic or
    exponentially aliased document runs into ``max_nodes`` and is refused."""
    if root is None:
        return
    stack: list[tuple[Node, int]] = [(root, 1)]
    visited = 0
    while stack:
        node, depth = stack.pop()
        visited += 1
        if visited > limits.max_nodes:
            raise IngestError(
                f"document expands to more than {limits.max_nodes} nodes (alias bomb?)"
            )
        if depth > limits.max_depth:
            raise IngestError(f"document nests deeper than {limits.max_depth} levels")
        stack.extend(_children(node, depth + 1))


def _children(node: Node, depth: int) -> Iterator[tuple[Node, int]]:
    if isinstance(node, SequenceNode):
        for child in node.value:
            yield child, depth
    elif isinstance(node, MappingNode):
        for key, value in node.value:
            yield key, depth
            yield value, depth


def _check_object_budget(root: Any, limits: Limits) -> None:
    stack: list[tuple[Any, int]] = [(root, 1)]
    visited = 0
    while stack:
        obj, depth = stack.pop()
        visited += 1
        if visited > limits.max_nodes:
            raise IngestError(f"document has more than {limits.max_nodes} nodes")
        if depth > limits.max_depth:
            raise IngestError(f"document nests deeper than {limits.max_depth} levels")
        if isinstance(obj, dict):
            stack.extend((v, depth + 1) for v in obj.values())
        elif isinstance(obj, list):
            stack.extend((v, depth + 1) for v in obj)


def _load_yaml(text: str, limits: Limits) -> tuple[Any, list[str]]:
    loader = _CfnLoader(text)
    try:
        node = loader.get_single_node()
        _check_yaml_budget(node, limits)
        data = loader.construct_document(node) if node is not None else None
    except yaml.YAMLError as exc:
        raise IngestError(f"YAML parse error: {exc}") from exc
    finally:
        loader.dispose()
    return data, loader.unknown_tags


def _load_json(text: str, limits: Limits) -> Any:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise IngestError(f"JSON parse error: {exc}") from exc
    _check_object_budget(data, limits)
    return data


def load_json_document(text: str, limits: Limits) -> Any:
    """``json.loads`` with the depth / node budgets (shared with the Terraform reader)."""
    return _load_json(text, limits)


def read_template(path: Path, limits: Limits) -> str:
    """Read one input file: a regular, non-symlink file within ``max_bytes``."""
    if path.is_symlink():
        raise IngestError(f"{path}: symbolic links are not followed")
    if not path.is_file():
        raise IngestError(f"{path}: not a regular file")
    if path.stat().st_size > limits.max_bytes:
        raise IngestError(f"{path}: larger than --max-bytes ({limits.max_bytes})")
    with path.open("rb") as fh:
        raw = fh.read(limits.max_bytes + 1)
    if len(raw) > limits.max_bytes:
        raise IngestError(f"{path}: larger than --max-bytes ({limits.max_bytes})")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IngestError(f"{path}: not valid UTF-8: {exc}") from exc


# --------------------------------------------------------------------------- #
# References
# --------------------------------------------------------------------------- #


def _sub_names(value: Any) -> Iterator[str]:
    """Names in ``Fn::Sub`` templates: ``${Name}`` / ``${Name.Attr}`` (not ``${!lit}``)."""
    template = value[0] if isinstance(value, list) and value else value
    local = (
        set(value[1])
        if isinstance(value, list) and len(value) > 1 and isinstance(value[1], dict)
        else set()
    )
    if not isinstance(template, str):
        return
    for match in _SUB_RE.finditer(template):
        name = match.group(1).split(".", 1)[0].strip()
        if name not in local:
            yield name


def _intrinsic_names(obj: dict[Any, Any]) -> Iterator[str]:
    ref = obj.get("Ref")
    if isinstance(ref, str):
        yield ref
    getatt = obj.get("Fn::GetAtt")
    if isinstance(getatt, list) and getatt and isinstance(getatt[0], str):
        yield getatt[0]
    elif isinstance(getatt, str):
        yield getatt.split(".", 1)[0]
    if "Fn::Sub" in obj:
        yield from _sub_names(obj["Fn::Sub"])


def collect_reference_names(value: Any) -> list[str]:
    """Every name referenced by ``Ref`` / ``Fn::GetAtt`` / ``Fn::Sub`` below ``value``."""
    names: list[str] = []
    stack = [value]
    while stack:
        obj = stack.pop()
        if isinstance(obj, dict):
            names.extend(_intrinsic_names(obj))
            stack.extend(obj.values())
        elif isinstance(obj, list):
            stack.extend(obj)
    return names


# --------------------------------------------------------------------------- #
# Resources
# --------------------------------------------------------------------------- #


def _literal_tags(properties: dict[Any, Any]) -> tuple[tuple[str, str], ...]:
    """``Tags`` entries whose Key and Value are both plain strings, redacted, sorted."""
    raw = properties.get("Tags")
    if not isinstance(raw, list):
        return ()
    pairs: dict[str, str] = {}
    for entry in raw:
        if isinstance(entry, dict) and isinstance(entry.get("Key"), str):
            value = entry.get("Value")
            if isinstance(value, str):
                pairs[entry["Key"]] = value
    redacted = secret_safety.redact(pairs)
    return tuple(sorted((str(k), str(v)) for k, v in redacted.items()))


def _sam_events(props: dict[Any, Any]) -> tuple[list[str], bool]:
    """Names that trigger a SAM function or state machine, and whether an API event
    leaves its API implicit. Reads ``Properties.Events`` only (never evaluated)."""
    events = props.get("Events")
    sources: list[str] = []
    implicit = False
    if not isinstance(events, dict):
        return sources, implicit
    for key in sorted(events, key=str):
        event = events[key]
        kind = event.get("Type") if isinstance(event, dict) else None
        if kind not in _SAM_EVENT_SOURCES:
            continue
        eprops = event.get("Properties")
        eprops = eprops if isinstance(eprops, dict) else {}
        found = collect_reference_names(eprops)
        sources.extend(found)
        wanted = _SAM_IMPLICIT_API.get(kind)
        if wanted is not None and not collect_reference_names(eprops.get(wanted)):
            implicit = True
    return sources, implicit


def _globals_names(template_globals: dict[Any, Any], rtype: str) -> list[str]:
    """Names referenced by the ``Globals`` section of this SAM type (``Function``,
    ``Api`` ...). Only references are read: the section never changes a role."""
    section = template_globals.get(rtype.removeprefix(_SAM_PREFIX))
    return collect_reference_names(section) if isinstance(section, dict) else []


def _resource(
    logical_id: str,
    body: Any,
    known: frozenset[str],
    template_globals: dict[Any, Any] | None = None,
) -> tuple[IacResource, list[Diagnostic]]:
    if not _LOGICAL_ID_RE.match(logical_id):
        raise IngestError(
            f"resource logical id {logical_id!r} has characters outside [A-Za-z0-9._-]"
        )
    if not isinstance(body, dict) or not isinstance(body.get("Type"), str):
        raise IngestError(f"resource {logical_id!r} has no string Type")
    rtype = body["Type"]
    properties = body.get("Properties")
    props: dict[Any, Any] = properties if isinstance(properties, dict) else {}
    names = sorted(set(collect_reference_names(props)))
    notes: list[Diagnostic] = []
    fed_by: list[str] = []
    if rtype.startswith(_SAM_PREFIX):
        sources, implicit = _sam_events(props)
        fed_by = sorted({n for n in sources if n in known and n != logical_id})
        if implicit:
            notes.append(Diagnostic(logical_id, rtype, "implicit-api", _SAM_IMPLICIT_DETAIL))
        inherited = _globals_names(template_globals or {}, rtype)
        names = sorted({*names, *(n for n in inherited if n in known)})
    refs = tuple(n for n in names if n in known and n != logical_id and n not in fed_by)
    notes += [
        Diagnostic(logical_id, rtype, "unresolved-reference", n)
        for n in names
        if n not in known and not n.startswith(_PSEUDO_PREFIX) and n != logical_id
    ]
    return (
        IacResource(
            address=logical_id,
            native_type=rtype,
            tags=_literal_tags(props),
            config_digest=compute_config_digest(props),
            conditional="Condition" in body,
            refs=refs,
            fed_by=tuple(fed_by),
        ),
        notes,
    )


def _name_sets(template: dict[Any, Any]) -> tuple[frozenset[str], frozenset[str]]:
    resources = template.get("Resources")
    if not isinstance(resources, dict) or not resources:
        raise IngestError("template has no Resources section")
    params = template.get("Parameters")
    declared = frozenset(str(k) for k in params) if isinstance(params, dict) else frozenset()
    return frozenset(str(k) for k in resources), declared


def _transform_note(transform: Any) -> Diagnostic:
    """The one template-level note for a ``Transform`` (SAM or any other macro)."""
    names = transform if isinstance(transform, list) else [transform]
    if SAM_TRANSFORM in names:
        detail = (
            "SAM is read statically: its implicit resources (execution roles, permissions, "
            "the implicit API) are not created"
        )
    else:
        detail = "Transform is not applied"
    return Diagnostic("", "", "transform-not-expanded", detail)


def graph_from_template(
    template: Any, limits: Limits
) -> tuple[list[IacResource], list[Diagnostic]]:
    """Resources and notes of one parsed template (sorted by logical id)."""
    if not isinstance(template, dict):
        raise IngestError("template is not a mapping")
    known, declared = _name_sets(template)
    if len(known) > limits.max_resources:
        raise IngestError(f"template has more than {limits.max_resources} resources")
    resources: list[IacResource] = []
    notes: list[Diagnostic] = []
    if "Transform" in template:
        notes.append(_transform_note(template["Transform"]))
    raw_globals = template.get("Globals")
    template_globals = raw_globals if isinstance(raw_globals, dict) else {}
    for logical_id in sorted(known):
        res, res_notes = _resource(
            logical_id, template["Resources"][logical_id], known, template_globals
        )
        resources.append(res)
        notes.extend(n for n in res_notes if n.detail not in declared)
        if res.conditional:
            notes.append(
                Diagnostic(
                    res.address, res.native_type, "conditional", "has a Condition: may not exist"
                )
            )
    return resources, notes


def parse_text(
    text: str, source_name: str, limits: Limits
) -> tuple[list[IacResource], list[Diagnostic]]:
    """Parse one template's text (JSON when it starts with ``{``, else YAML)."""
    unknown: list[str] = []
    if text.lstrip().startswith("{"):
        data = _load_json(text, limits)
    else:
        data, unknown = _load_yaml(text, limits)
    try:
        resources, notes = graph_from_template(data, limits)
    except IngestError as exc:
        raise IngestError(f"{source_name}: {exc}") from exc
    notes.extend(Diagnostic("", "", "unknown-tag", f"!{tag}") for tag in sorted(set(unknown)))
    return resources, notes


def parse_files(paths: list[Path], limits: Limits) -> IacGraph:
    """Parse templates (sorted by path) into one graph; a repeated logical id is an error."""
    resources: list[IacResource] = []
    notes: list[Diagnostic] = []
    owner: dict[str, str] = {}
    for path in sorted(paths, key=lambda p: p.as_posix()):
        found, file_notes = parse_text(read_template(path, limits), path.name, limits)
        for res in found:
            if res.address in owner:
                raise IngestError(
                    f"logical id {res.address!r} is declared in {owner[res.address]} and {path.name}"
                )
            owner[res.address] = path.name
        resources.extend(found)
        notes.extend(file_notes)
    if len(resources) > limits.max_resources:
        raise IngestError(f"more than {limits.max_resources} resources in total")
    resources.sort(key=lambda r: r.address)
    notes.sort(key=lambda d: (d.address, d.reason, d.detail))
    return IacGraph(resources=tuple(resources), notes=tuple(notes))
