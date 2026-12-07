"""Read ``mappings/iac-types.yaml``: native IaC type -> how ingest treats it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from rule_engine.constants import RESOURCE_TYPES, resolve_bundled_dir
from rule_engine.iac.limits import IngestError

#: The row kinds a type can have (the one key each row carries).
KINDS = ("role", "container", "plumbing", "ignore", "opaque")
_ROW_KEYS = frozenset((*KINDS, "domain"))


@dataclass(frozen=True)
class TypeRow:
    """How one native type is treated. ``role``/``domain`` only for kind ``role``."""

    kind: str
    role: str = ""
    domain: str = ""
    #: For kind ``container`` only: the container kind (``vpc`` or ``subnet``).
    container: str = ""


def type_map_path() -> Path:
    """Path of the bundled ``iac-types.yaml`` (repo, package payload or CWD)."""
    return resolve_bundled_dir("mappings") / "iac-types.yaml"


def _row(provider: str, native: str, raw: Any) -> TypeRow:
    where = f"iac-types.yaml: {provider}.{native}"
    if not isinstance(raw, dict) or not raw:
        raise IngestError(f"{where} must be a non-empty mapping")
    unknown = sorted(set(raw) - _ROW_KEYS)
    kinds = sorted(set(raw) & set(KINDS))
    if unknown or len(kinds) != 1:
        raise IngestError(f"{where} needs exactly one of {list(KINDS)} (got {sorted(raw)})")
    kind = kinds[0]
    if kind == "container":
        return TypeRow(kind=kind, container=str(raw["container"]))
    if kind != "role":
        return TypeRow(kind=kind)
    role, domain = str(raw["role"]), str(raw.get("domain", ""))
    if role not in RESOURCE_TYPES:
        raise IngestError(f"{where}: role {role!r} is not one of the 16 roles")
    if not domain.isidentifier():
        raise IngestError(f"{where}: a role row needs a `domain` (a file stem)")
    return TypeRow(kind="role", role=role, domain=domain)


def load_type_map(provider: str, path: Path | None = None) -> dict[str, TypeRow]:
    """Return ``{native type: TypeRow}`` for ``provider`` (exact, case-sensitive keys)."""
    source = path or type_map_path()
    try:
        data = yaml.safe_load(source.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise IngestError(f"cannot read type table {source}: {exc}") from exc
    table = data.get(provider) if isinstance(data, dict) else None
    if not isinstance(table, dict):
        raise IngestError(f"{source} has no table for provider {provider!r}")
    return {str(k): _row(provider, str(k), v) for k, v in sorted(table.items())}
