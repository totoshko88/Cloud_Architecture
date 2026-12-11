"""Icon Resolver.

Maps a Normalized Resource Type + Provider to a draw.io style string and brand
color, sourced from the profile's authoritative asset pack. Also resolves the
Boundary and Network Boundary container group styles. The resolver never emits a
placeholder: an unmapped type produces an unresolved-type error and a missing or
unreadable asset pack produces an asset-source error (Requirement 2, AC1-AC10).

Public interface (design.md "Icon Resolver")::

    resolve_icon(resource_type, provider) -> {style_string, brand_hex, icon_source}
    resolve_container(kind, provider)     -> {style_string}

Each provider's mapping lives at ``mappings/<provider>-icons.yaml`` at the
repository root. Every file declares a top-level ``provider``, ``asset_pack``,
and ``icon_source``; a ``resources`` table keyed by Normalized Resource Type; and
a ``containers`` table keyed by container kind (``boundary`` /
``network_boundary``). The AWS file keeps the two structural types only under
``containers``; the other profiles list them under both ``resources`` and
``containers``. ``resolve_icon`` handles both layouts by falling back from
``resources`` to ``containers`` for the two structural types.
"""

from __future__ import annotations

import copy
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, TypeGuard

import yaml

from rule_engine import mapping_tree
from rule_engine.constants import CONTAINER_KINDS, ICON_SOURCES, PROVIDERS, resolve_bundled_dir
from rule_engine.constants import NEUTRAL_RESOURCE_TYPES as RESOURCE_TYPES  # noqa: F401  (public re-export)

# ---------------------------------------------------------------------------
# Domain constants (re-exported from rule_engine.constants, the single source)
# ---------------------------------------------------------------------------

#: A brand color must be a single ``#`` followed by exactly six hex digits.
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

# mappings/<provider>-icons.yaml. Resolved from the repo root (dev), the bundled
# package payload (pip / Kiro-Power install), or the CWD (bootstrapped
# workspace) — so icons resolve to the real mapping in every install shape,
# not just a repo checkout.
_MAPPINGS_DIR = resolve_bundled_dir("mappings")

# Workspace-local roles/icon overlay (Theme 6 / REVIEW.md G17; one merged tree
# since 1.10.12, see :mod:`rule_engine.mapping_tree`). A workspace that needs a
# role the bundled mapping lacks drops ``mappings/local/<provider>-icons.yaml``.
# Every existing overlay — ``<bundled>/local`` then ``<workspace>/mappings/local`` —
# is merged OVER the bundled mapping, per key (``resources`` / ``containers``
# entry by entry); every other key keeps the bundled value, so a later engine
# upgrade still delivers its corrected styles. ``rule-engine-init`` never copies
# or overwrites ``mappings/local/``. Absent, resolution is unchanged.


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class IconResolverError(Exception):
    """Base class for Icon Resolver errors."""


class UnresolvedTypeError(IconResolverError):
    """Raised when a Normalized Resource Type is absent from a provider's map.

    Carries the offending ``resource_type`` and ``provider``. The resolver emits
    no style string and no placeholder icon and leaves the input unchanged
    (Requirement 2 AC8).
    """

    def __init__(self, resource_type: str, provider: str) -> None:
        self.resource_type = resource_type
        self.provider = provider
        super().__init__(
            f"unresolved-type: resource_type {resource_type!r} is not mapped "
            f"for provider {provider!r}"
        )


class AssetSourceError(IconResolverError):
    """Raised when a provider's authoritative asset pack cannot be used.

    This covers an unknown provider, a missing or unreadable mapping file, and a
    malformed or incomplete mapping. Carries the affected ``provider``. The
    resolver emits no icon identifier, brand color, or placeholder and leaves the
    input unchanged (Requirement 2 AC10).
    """

    def __init__(self, provider: str, reason: str) -> None:
        self.provider = provider
        self.reason = reason
        super().__init__(f"asset-source: provider {provider!r} asset pack unavailable: {reason}")


# ---------------------------------------------------------------------------
# Mapping loading
# ---------------------------------------------------------------------------


def _mapping_path(provider: str) -> Path:
    return _MAPPINGS_DIR / f"{provider}-icons.yaml"


def load_mapping(provider: str) -> dict[str, Any]:
    """Load and return the parsed icon mapping for ``provider``.

    Returns a fresh deep copy each call (so a caller cannot corrupt the cache),
    backed by a cached file read + parse — the mapping file is static at runtime
    and was otherwise re-read and re-parsed once per resolved node/resource.

    Raises :class:`AssetSourceError` (naming the provider) when the provider is
    not a member of :data:`PROVIDERS`, when the mapping file is missing or
    unreadable, or when the parsed mapping is malformed (not a mapping, or
    missing the top-level ``icon_source`` / ``asset_pack`` provenance keys).
    """
    return copy.deepcopy(_load_mapping_cached(provider, str(mapping_tree.workspace_root())))


@lru_cache(maxsize=len(PROVIDERS) or None)
def _load_mapping_cached(provider: str, workspace: str = "") -> dict[str, Any]:
    # ``workspace`` is part of the cache key only: the overlay below is read from
    # :func:`mapping_tree.workspace_root`, so a changed ``RULE_ENGINE_WORKSPACE`` (or
    # working directory) must not be served the mapping merged for the previous one.
    if provider not in PROVIDERS:
        raise AssetSourceError(
            provider,
            f"not a recognized provider (expected one of {', '.join(PROVIDERS)})",
        )

    path = _mapping_path(provider)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AssetSourceError(provider, f"cannot read {path}: {exc}") from exc

    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise AssetSourceError(provider, f"cannot parse {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise AssetSourceError(provider, f"{path} does not contain a mapping")

    # Workspace-local overlay (Theme 6): merge mappings/local/<provider>-icons.yaml
    # over the bundled mapping, per-key, BEFORE the provenance check — so an
    # overlay may add/override a role without re-declaring asset_pack/icon_source
    # (those are inherited from the bundled mapping). A malformed overlay fails
    # loudly, naming its own path, rather than being silently ignored.
    try:
        data = mapping_tree.apply_provider_overlays(provider, data, _MAPPINGS_DIR)
    except mapping_tree.MappingTreeError as exc:
        raise AssetSourceError(provider, f"local overlay {exc.path}: {exc.reason}") from exc

    # Provenance keys must be present so every resolved icon/color can be
    # attributed to the declared asset pack (Requirement 2 AC9).
    if not data.get("asset_pack"):
        raise AssetSourceError(provider, f"{path} declares no asset_pack")
    icon_source = data.get("icon_source")
    if icon_source not in ICON_SOURCES:
        raise AssetSourceError(
            provider,
            f"{path} declares icon_source {icon_source!r}; "
            f"expected one of {', '.join(ICON_SOURCES)}",
        )

    return data


def _require_str(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and value != ""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def resolve_icon(resource_type: str, provider: str) -> dict[str, str]:
    """Resolve ``resource_type`` for ``provider`` to a draw.io icon.

    Returns a dict with keys ``style_string`` (non-empty draw.io style),
    ``brand_hex`` (``#RRGGBB``), and ``icon_source`` (``builtin`` or ``custom``,
    taken from the mapping's top-level provenance).

    Lookup order: the provider's ``resources`` table first, then — for the two
    structural types ``boundary`` and ``network_boundary`` only — a fallback to
    the ``containers`` table (the AWS layout keeps those two only under
    ``containers``).

    Raises :class:`AssetSourceError` when the provider or its asset pack is
    unavailable, and :class:`UnresolvedTypeError` when the type is not mapped for
    the provider. On either error no style string and no placeholder are emitted
    and the inputs are left unchanged (Requirement 2 AC8, AC10).
    """
    data = load_mapping(provider)
    icon_source = data["icon_source"]

    resources = data.get("resources") or {}
    containers = data.get("containers") or {}
    if not isinstance(resources, dict) or not isinstance(containers, dict):
        raise AssetSourceError(provider, "resources/containers are not mappings")

    entry = resources.get(resource_type)
    if entry is None and resource_type in CONTAINER_KINDS:
        # AWS keeps the structural types only under `containers`.
        entry = containers.get(resource_type)

    if entry is None:
        # 1.11.0 WS10 (Req 9.5/9.6): before failing, try the render->index
        # bridge — an EXACT-name asset from the per-slug index — so a standard
        # but un-mapped service draws its official icon instead of hard-failing.
        # The bridge is exact-slug only (never a look-alike); None means no exact
        # asset, so the resolver stays fail-honest and raises unchanged.
        from rule_engine.asset_index import bridge_resolve_style

        bridged = bridge_resolve_style(resource_type, provider)
        if bridged is not None:
            return bridged
        raise UnresolvedTypeError(resource_type, provider)

    if not isinstance(entry, dict):
        raise AssetSourceError(provider, f"mapping entry for {resource_type!r} is malformed")

    style = entry.get("style")
    brand_hex = entry.get("brand_hex")

    if not _require_str(style):
        raise AssetSourceError(provider, f"mapping entry for {resource_type!r} has no style string")
    if not _require_str(brand_hex) or not _HEX_COLOR_RE.match(brand_hex):
        raise AssetSourceError(
            provider,
            f"mapping entry for {resource_type!r} has no valid #RRGGBB brand_hex",
        )

    return {
        "style_string": style,
        "brand_hex": brand_hex,
        "icon_source": icon_source,
    }


def glyph_key_of_style(style: str) -> str:
    """The glyph a draw.io style draws (1.14.0, RE-FB-002): the ``iconRef``
    (an inlined asset keeps its source path there), else the ``image`` path,
    else the aws4 ``resIcon``. ``""`` when the style names none. An inline
    ``data:`` image without ``iconRef`` is not a key (nothing names it)."""
    found: dict[str, str] = {}
    for m in re.finditer(r"(?:^|;)(iconRef|image|resIcon)=([^;]+)", style or ""):
        found.setdefault(m.group(1), m.group(2).strip())
    for k in ("iconRef", "image", "resIcon"):
        v = found.get(k, "")
        if v and not v.startswith("data:"):
            return v
    return ""


def role_glyph(role: str, provider: str) -> dict[str, str] | None:
    """``{"glyph", "family", "badge"}`` for ``role`` under ``provider`` (1.14.0,
    RE-FB-002), or ``None`` when the role is not in the provider's mapping.

    ``glyph`` is the drawn glyph (:func:`glyph_key_of_style`); ``family`` the
    mapping's optional ``glyph_family`` (glyphs that read as one at 48px, e.g.
    Bedrock and Bedrock AgentCore), else the glyph itself; ``badge`` the
    optional short role tag (``GR``, ``KB``) drawn on the node when another
    role of the same family shares the canvas. Never raises on a bad provider:
    a canvas whose provider is unknown simply gets no badges."""
    try:
        data = _load_mapping_cached(provider, str(mapping_tree.workspace_root()))
    except AssetSourceError:
        return None
    entry = (data.get("resources") or {}).get(role)
    if not isinstance(entry, dict):
        return None
    glyph = glyph_key_of_style(str(entry.get("style") or ""))
    family = str(entry.get("glyph_family") or "").strip() or glyph
    badge = str(entry.get("badge") or "").strip()
    return {"glyph": glyph, "family": family, "badge": badge}


def resolve_container(kind: str, provider: str) -> dict[str, str]:
    """Resolve the container group style for ``kind`` under ``provider``.

    ``kind`` must be one of :data:`~rule_engine.constants.CONTAINER_KINDS`: the
    mandatory ``boundary`` / ``network_boundary`` pair every profile declares, or
    an optional nested level (``region``, ``availability_domain``,
    ``fault_domain``, ``subnet``) that only some profiles (OCI) declare. Returns
    exactly one style per kind as ``{"style_string": <style>}`` (Requirement 2
    AC6), read from the mapping's ``containers`` table.

    Raises :class:`UnresolvedTypeError` when ``kind`` is not a container kind or
    is absent from the provider's ``containers`` table, and
    :class:`AssetSourceError` when the provider or its asset pack is unavailable
    or declares no style for the kind.
    """
    data = load_mapping(provider)

    if kind not in CONTAINER_KINDS:
        raise UnresolvedTypeError(kind, provider)

    containers = data.get("containers") or {}
    if not isinstance(containers, dict):
        raise AssetSourceError(provider, "containers is not a mapping")

    entry = containers.get(kind)
    if entry is None:
        raise UnresolvedTypeError(kind, provider)
    if not isinstance(entry, dict):
        raise AssetSourceError(provider, f"container entry for {kind!r} is malformed")

    style = entry.get("style")
    if not _require_str(style):
        # A profile that declares no container group style for its Boundary or
        # Network Boundary is a profile-convention / asset-source error.
        raise AssetSourceError(provider, f"container {kind!r} declares no group style")

    return {"style_string": style}
