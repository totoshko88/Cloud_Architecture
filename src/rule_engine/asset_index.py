"""Asset Index & Icon Fallback.

The Icon Resolver (:mod:`rule_engine.icon_resolver`) maps the nine *neutral*
resource types to a provider's built-in draw.io stencil. Real diagrams, however,
often reference **specific** services that are newer than, or simply absent from,
the built-in ``mxgraph.*`` stencil libraries — for example ``AWS DevOps agent``,
``AWS FinOps agent``, or ``AWS Security agent``. For those, the deterministic
answer is to fall back to the provider's **official icon asset pack** (the SVG or
PNG shipped by the cloud vendor) rather than emit an unresolved placeholder.

This module indexes a local directory of unpacked official asset packs and
resolves a free-form service name to the best available asset, in this order:

1. **built-in stencil** — when the service maps to a known ``mxgraph.<lib>.*``
   stencil id (the preferred, editable form),
2. **official asset file** — the vendor SVG (preferred) or PNG from the pack,
3. **unresolved** — no asset found; the caller must supply one.

The index is provider-scoped and content-addressable by a normalized *slug* of
the service name, so ``"AWS Security Agent"``, ``"security-agent"`` and
``"Security  Agent"`` all resolve to the same entry.

Pack layouts understood (see steering ``asset-packs.md``):

- **aws**   ``Architecture-Service-Icons_*/Arch_<Category>/<size>/Arch_<Service>_<size>.svg``
            and ``Resource-Icons_*/Res_<Category>/<size>/Res_<Service>_<size>.svg``
- **azure** ``Azure_Public_Service_Icons/Icons/<category>/NNNNN-icon-service-<Name>.svg``
- **gcp**   ``Category Icons/<category>/... .svg`` and ``Unique Icons/<product>/SVG/<Name>-....svg``
- **oci**   a draw.io ``<mxlibrary>`` (``OCI Library.xml``); OCI ships shapes, not
            per-service SVGs, so OCI fallback resolves to the library id.

This module performs no network access: it only reads a local asset root that a
build step (or the ``add-a-provider`` runbook) has populated. The asset root is
never committed; it is produced on demand and lives outside version control.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from rule_engine.constants import PROVIDERS, resolve_bundled_dir  # single source of truth
from rule_engine.mapping_tree import load_roles

logger = logging.getLogger(__name__)

# Preferred asset formats, best first. SVG is vector (scales cleanly in draw.io);
# PNG is the raster fallback.
_PREFERRED_EXTS = (".svg", ".png")


# ---------------------------------------------------------------------------
# Name normalization
# ---------------------------------------------------------------------------

# Vendor prefixes / decoration stripped before slugging so that
# "Amazon Simple Storage Service", "AWS S3" and "S3" collapse toward a common
# core where possible. We keep this conservative: we strip only unambiguous
# vendor words and size/format suffixes.
#
# ``service``, ``cloud`` and ``public`` are deliberately NOT stripped (R6.6):
# they carry meaning in real service names, so stripping them collapsed distinct
# services onto one slug and made one of them unreachable. "Private Link" and
# "Private Link Service", or "Cloud SQL" and "SQL", must keep distinct slugs.
_STRIP_TOKENS = (
    "amazon",
    "aws",
    "arch",
    "res",
    "icon",
    "azure",
    "microsoft",
    "google",
    "gcp",
    "oracle",
    "oci",
    "color",
    "rgb",
    "dark",
    "light",
)

_SIZE_SUFFIX_RE = re.compile(r"(?:^|[-_ ])(?:16|24|32|48|64|128|256|512)(?:px)?$", re.I)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_slug(name: str, *, strip_vendor: bool = False) -> str:
    """Return a canonical slug for a service/file name.

    ``"AWS Security Agent"`` -> ``"aws-security-agent"`` (default), or
    ``"security-agent"`` when ``strip_vendor`` is set. Slugs are lowercase,
    hyphen-separated, and free of size/format decoration. An empty result is
    returned as the empty string.
    """
    text = name.strip().lower()
    # Drop a file extension if present.
    text = re.sub(r"\.[a-z0-9]+$", "", text)
    # Normalize separators to spaces.
    text = _NON_ALNUM_RE.sub(" ", text)
    # Drop trailing size tokens like "32", "512".
    text = _SIZE_SUFFIX_RE.sub("", text).strip()
    tokens = [t for t in text.split() if t]
    if strip_vendor:
        tokens = [t for t in tokens if t not in _STRIP_TOKENS]
    # Also drop bare size tokens anywhere.
    tokens = [t for t in tokens if not re.fullmatch(r"(?:16|24|32|48|64|128|256|512)", t)]
    return "-".join(tokens)


# ---------------------------------------------------------------------------
# Index model
# ---------------------------------------------------------------------------


class AssetIndex(dict):
    """A ``{slug: AssetEntry}`` mapping that also carries slug ambiguity.

    Behaves exactly like the plain ``dict`` every caller used before, so it is a
    drop-in replacement. The extra :attr:`ambiguous` map records, per slug, the
    distinct services that normalise to that one slug (the collision case the
    indexer previously only logged). :func:`resolve_asset` reads it to return
    ``unresolved`` with candidates for an ambiguous exact slug (R6.7)."""

    #: slug -> tuple of distinct display names competing for that slug.
    ambiguous: dict[str, tuple]

    def __init__(self, *args, ambiguous: dict[str, tuple] | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.ambiguous = dict(ambiguous or {})


@dataclass
class AssetEntry:
    """One indexed official asset for a provider."""

    provider: str
    slug: str  # vendor-stripped canonical slug (primary key within provider)
    display_name: str  # human-readable service name derived from the file
    path: str  # path to the asset file, relative to the asset root
    ext: str  # ".svg" or ".png"
    category: str = ""  # source category folder, when known


@dataclass
class ResolvedAsset:
    """Result of :func:`resolve_asset`."""

    provider: str
    query: str
    source: str  # "builtin" | "official-asset" | "unresolved"
    stencil: str | None = None  # mxgraph stencil id, when source == builtin
    asset_path: str | None = None  # official file path, when source == official-asset
    ext: str | None = None
    note: str = ""
    # The distinct services that share an ambiguous exact slug (R6.7). Populated
    # (with source == "unresolved") when the exact slug is claimed by more than
    # one distinct service, so the caller chooses rather than the index guessing.
    candidates: tuple = ()


# ---------------------------------------------------------------------------
# Per-provider pack scanning
# ---------------------------------------------------------------------------


def _iter_files(root: Path) -> list[Path]:
    """Return every file under ``root`` in a **deterministic** order (v1.6.1).

    ``os.walk`` yields entries in the filesystem's readdir order, which differs
    between platforms (APFS hash order on macOS, ext4 hash-tree order on Linux).
    Before 1.6.1 the indexer kept the *first* file seen for a slug, so the
    committed icon index depended on the machine that built it: permuting the
    walk changed 15 of the 32 aws/azure role references. The walk is now sorted,
    and :func:`index_provider` no longer depends on order at all (it ranks every
    candidate explicitly); sorting keeps the collision warnings stable too."""
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        # Skip mac cruft; sort in place so os.walk descends in a stable order.
        dirnames[:] = sorted(d for d in dirnames if d != "__MACOSX")
        for name in sorted(filenames):
            if name == ".DS_Store":
                continue
            out.append(Path(dirpath) / name)
    return out


# Candidate ranking (v1.6.1). Several files in a pack normalise to one slug: the
# same service in SVG and PNG, in four sizes (AWS 16/32/48/64), in a Dark/Light
# variant, or — Azure — the byte-identical icon filed under two category folders.
# The indexer keeps exactly one, chosen by an explicit rank instead of by which
# file the directory walk happened to reach first.
_SIZE_TOKEN_RE = re.compile(r"(?:^|[-_ ])(16|24|32|48|64|128|256|512)(?:px)?(?=$|[-_ ])", re.I)
_VARIANT_TOKEN_RE = re.compile(r"(?:^|[-_ ])(?:dark|light)(?=$|[-_ ])", re.I)

#: Preferred icon size, best first; an unsized file ranks after every listed
#: size. 32 comes first because it is the size every committed icon index has
#: resolved the AWS Architecture icons to, so making the choice explicit changes
#: no committed reference. Preferring a different size (the 64px artwork is the
#: closest to the 78px node footprint) is a deliberate re-index, not a hotfix:
#: it re-points every AWS image reference.
_SIZE_PREFERENCE = (32, 48, 64, 16, 24, 128, 256, 512)


def _candidate_rank(path: Path, ext: str) -> tuple:
    """Rank one candidate file for its slug; a lower tuple is better.

    1. format — SVG before PNG (vector scales cleanly in draw.io);
    2. variant — the base icon before a Dark/Light variant;
    3. size — per :data:`_SIZE_PREFERENCE`.

    Candidates equal on all three are broken by path (see :func:`index_provider`).
    """
    ext_rank = {".svg": 0, ".png": 1}.get(ext, 2)
    stem = path.stem
    variant_rank = 1 if _VARIANT_TOKEN_RE.search(stem) else 0
    size_match = _SIZE_TOKEN_RE.search(stem)
    size = int(size_match.group(1)) if size_match else None
    size_rank = _SIZE_PREFERENCE.index(size) if size in _SIZE_PREFERENCE else len(_SIZE_PREFERENCE)
    return (ext_rank, variant_rank, size_rank)


def _is_better_candidate(rank: tuple, rel_path: str, best_rank: tuple, best_path: str) -> bool:
    """True when a candidate beats the current best for its slug.

    The rank decides; equal ranks are broken by the **greater** relative path.
    In the shipped packs an equal rank only happens for the same Azure icon filed
    under two category folders (byte-for-byte identical files), so the tie-break
    never changes what renders — it only has to be stable. Descending order is
    the one that reproduces the reference the goldens already embed (the Azure
    CDN icon under ``networking/``, not ``app services/``)."""
    if rank != best_rank:
        return rank < best_rank
    return rel_path > best_path


def _base_display(display: str) -> str:
    """A display name with size and Dark/Light decoration removed.

    Used only to decide whether a slug collision is worth a warning: two files
    that differ just by size or theme are the same service, not a collision."""
    text = _VARIANT_TOKEN_RE.sub(" ", display)
    text = _SIZE_TOKEN_RE.sub(" ", text)
    return normalize_slug(text)


def _disambiguated_slug(slug: str, entry: AssetEntry, taken: dict[str, AssetEntry]) -> str:
    """A stable, collision-free key for the LOSER of a slug collision (R4.2).

    The winner of a collision keeps the bare ``slug``; every loser is recorded
    under ``<slug>--<disambiguator>`` so it stays reachable from the index rather
    than being shadowed. The disambiguator is a deterministic function of the
    losing service alone:

    1. the vendor-*un*stripped normalised slug (the token that distinguishes the
       services — e.g. ``azure-firewall`` vs the bare ``firewall``), else the
       loser's file stem slug;
    2. if two losers still land on the same key, a numeric suffix by insertion
       order (already sorted, so deterministic).

    The extra tokens push the disambiguated key strictly *after* the winner in
    both the exact-slug lookup (which never sees it) and the token subsequence
    matcher (which prefers the fewest extra tokens and the shortest slug), so the
    engine's own role resolution is unaffected (R4.5)."""
    distinguisher = normalize_slug(entry.display_name, strip_vendor=False)
    if not distinguisher or distinguisher == slug:
        distinguisher = normalize_slug(Path(entry.path).stem, strip_vendor=False)
    base = f"{slug}--{distinguisher}" if distinguisher else f"{slug}--dup"
    candidate = base
    n = 2
    while candidate in taken:
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def _best_ext(path: Path) -> str | None:
    ext = path.suffix.lower()
    return ext if ext in _PREFERRED_EXTS else None


def _aws_display(path: Path) -> str:
    # Arch_Amazon-WorkSpaces_32.svg -> "Amazon WorkSpaces"
    stem = path.stem
    stem = re.sub(r"^(?:Arch|Res)_", "", stem)
    stem = re.sub(r"_(?:16|24|32|48|64|128|256|512)$", "", stem)
    return stem.replace("-", " ").replace("_", " ").strip()


def _azure_display(path: Path) -> str:
    # 00028-icon-service-Batch-AI.svg -> "Batch AI"
    stem = path.stem
    stem = re.sub(r"^\d+-icon-service-", "", stem)
    return stem.replace("-", " ").replace("_", " ").strip()


def _gcp_display(path: Path) -> str:
    # Cloud_Storage-512-color.svg -> "Cloud Storage"
    stem = path.stem
    stem = re.sub(
        r"[-_](?:16|24|32|48|64|128|256|512)(?:[-_](?:color|rgb|dark|light))*$",
        "",
        stem,
        flags=re.I,
    )
    return stem.replace("_", " ").replace("-", " ").strip()


def _category_from_path(root: Path, path: Path) -> str:
    parts = path.relative_to(root).parts
    # Heuristic: the folder two levels above the file, else the parent.
    if len(parts) >= 3:
        return parts[-2] if parts[-2].upper() not in {"SVG", "PNG"} else parts[-3]
    if len(parts) >= 2:
        return parts[-2]
    return ""


_DISPLAY_FN = {
    "aws": _aws_display,
    "azure": _azure_display,
    "gcp": _gcp_display,
}


def _find_oci_stencils_json(root: Path) -> Path | None:
    """Locate the decoded OCI ``stencils.json`` at/under ``root``.

    Accepts ``root`` pointing directly at the file, at the ``oci-stencils``
    folder, or at the asset root that contains it."""
    if root.is_file() and root.name == "stencils.json":
        return root
    for cand in (root / "stencils.json", root / "oci-stencils" / "stencils.json"):
        if cand.is_file():
            return cand
    matches = sorted(root.glob("**/stencils.json"))
    return matches[0] if matches else None


def _index_oci_stencils(root: Path) -> dict[str, AssetEntry]:
    """Index OCI from the decoded ``stencils.json`` (slug -> stencil metadata).

    Each entry's ``path`` is a ``<manifest>#<slug>`` reference (the same form the
    OCI mapping uses), and ``ext`` is ``.stencil`` to mark an embedded glyph
    rather than a file. The ``category`` is taken from the stencil title prefix
    (``"Networking - CDN"`` -> ``Networking``). ``display_name`` is the title's
    service part."""
    manifest = _find_oci_stencils_json(root)
    if manifest is None:
        return AssetIndex()
    data = json.loads(manifest.read_text(encoding="utf-8"))
    rel = "assets/vendor/oci-stencils/stencils.json"
    index: AssetIndex = AssetIndex()
    for slug, meta in data.items():
        title = str(meta.get("title") or slug)
        category = title.split(" - ", 1)[0] if " - " in title else ""
        service = title.split(" - ", 1)[-1] if " - " in title else title
        index[slug] = AssetEntry(
            provider="oci",
            slug=slug,
            display_name=service,
            path=f"{rel}#{slug}",
            ext=".stencil",
            category=category,
        )
    return index


def index_provider(provider: str, pack_root: str) -> dict[str, AssetEntry]:
    """Index one provider's unpacked official asset pack rooted at ``pack_root``.

    Returns a mapping of vendor-stripped slug -> :class:`AssetEntry`. When several
    files normalise to one slug for the SAME service (size/theme/format variants),
    exactly one is kept, chosen by :func:`_candidate_rank` (SVG before PNG, base
    icon before a Dark/Light variant, then :data:`_SIZE_PREFERENCE`) with a path
    tie-break — so the result is independent of filesystem enumeration order
    (v1.6.1).

    When two DISTINCT services normalise to one slug (a genuine collision), the
    winner is resolved by the same total, deterministic order and keeps the bare
    slug; each loser is recorded under a disambiguated slug
    (``<slug>--<disambiguator>``) rather than shadowed, so no service vanishes and
    no collision WARNING is emitted (v1.9.0 Part D; R4.1–R4.3). OCI is indexed
    from its decoded stencil library instead of a file tree.
    """
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}")
    root = Path(pack_root)

    # OCI ships no per-service files — its shapes live in a draw.io <mxlibrary>
    # decoded to a slug->stencil JSON by scripts/fetch_assets.py. Index that
    # instead of walking a file tree so all four providers land in one index.
    # ``pack_root`` may point at the stencils.json file, the oci-stencils dir, or
    # the asset root that contains it.
    if provider == "oci":
        return _index_oci_stencils(root)

    if not root.is_dir():
        raise FileNotFoundError(f"asset pack root not found: {pack_root}")

    display_fn = _DISPLAY_FN.get(provider, lambda p: p.stem.replace("-", " ").replace("_", " "))

    # First pass: for every (slug, distinct-service) pick that service's single
    # best file by the total candidate order (rank, then path tie-break). A
    # "distinct service" is keyed by :func:`_base_display` (size/theme variants
    # of one service collapse to one key). ``svc_best`` therefore holds one entry
    # per real service; several distinct services under one slug is the collision
    # case (v1.9.0 Part D).
    #   svc_best[slug][service_key] = (rank, rel_path, entry)
    svc_best: dict[str, dict[str, tuple]] = {}

    for path in _iter_files(root):
        ext = _best_ext(path)
        if ext is None:
            continue
        display = display_fn(path)
        slug = normalize_slug(display, strip_vendor=True)
        if not slug:
            continue
        rel_path = path.relative_to(root).as_posix()
        entry = AssetEntry(
            provider=provider,
            slug=slug,
            display_name=display,
            path=str(path.relative_to(root)),
            ext=ext,
            category=_category_from_path(root, path),
        )
        rank = _candidate_rank(path, ext)
        service_key = _base_display(display)
        per_slug = svc_best.setdefault(slug, {})
        current = per_slug.get(service_key)
        if current is None or _is_better_candidate(rank, rel_path, current[0], current[1]):
            per_slug[service_key] = (rank, rel_path, entry)

    # Second pass: for each slug pick the winning service by the SAME total,
    # deterministic order (candidate rank of the service's best file, then a path
    # tie-break, then the service key). The winner keeps the bare ``slug``; every
    # loser is recorded under a DISAMBIGUATED slug (``<slug>--<disambiguator>``)
    # rather than shadowed (R4.1, R4.2) — so no distinct service ever vanishes
    # from the index. No collision WARNING is emitted (R4.3): the collision is
    # resolved, not merely reported. The ``ambiguous`` map is still populated so
    # an exact-slug lookup for a genuinely contested slug returns the candidate
    # list (R6.7) instead of guessing.
    index: dict[str, AssetEntry] = {}
    ambiguous: dict[str, tuple] = {}
    for slug in sorted(svc_best):
        services = svc_best[slug]
        # Total order over the competing services: best candidate rank first,
        # then the file path, then the service key — every component is a stable
        # function of the (sorted) pack contents, so the winner is deterministic.
        ranked = sorted(
            services.items(),
            key=lambda kv: (kv[1][0], kv[1][1], kv[0]),
        )
        (_win_key, (_r, _p, win_entry)) = ranked[0]
        index[slug] = win_entry
        if len(ranked) == 1:
            continue
        # Genuine collision: distinct services normalised to one slug.
        names = sorted(e.display_name for (_k, (_rr, _pp, e)) in ranked)
        ambiguous[slug] = tuple(names)
        for _key, (_lr, _lp, lose_entry) in ranked[1:]:
            index[_disambiguated_slug(slug, lose_entry, index)] = lose_entry

    return AssetIndex({slug: index[slug] for slug in sorted(index)}, ambiguous=ambiguous)


# ---------------------------------------------------------------------------
# Built-in stencil hints (a small, high-value subset; extend via mappings)
# ---------------------------------------------------------------------------

# Known service slug -> built-in mxgraph stencil id. This is intentionally a
# thin, curated set: the nine neutral types are already handled by the Icon
# Resolver; this table lets the asset resolver prefer an editable built-in
# stencil for a few common *specific* services before falling back to a file.
#
# NOTE (1.10.2): AWS now uses official SVG file paths (like Azure/GCP), so no
# AWS entries here — all AWS icons resolve to the official pack files.
_BUILTIN_STENCILS: dict[str, dict[str, str]] = {
    # AWS: empty — uses official SVG pack (1.10.2 migration)
    "aws": {},
    # Azure: uses azure2 image shapes (file paths), not mxgraph stencils
    # GCP: uses official pack file paths, not mxgraph.gcp2 stencils
    # OCI: embedded stencils from OCI Library.xml, resolved through stencils.json
}


def _singularize(token: str) -> str:
    """Naive singular form: drop a trailing plural 's' (keeps short tokens intact)."""
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _canon_tokens(tokens: list[str]) -> list[str]:
    return [_singularize(t) for t in tokens]


def _tokens_are_contiguous_run(needle: list[str], haystack: list[str]) -> bool:
    """True when ``needle`` appears as a contiguous run of whole tokens in ``haystack``.

    Comparison is singular-insensitive (``vaults`` matches ``vault``). As a
    secondary check, the concatenated (de-spaced) forms are compared so that a
    packed filename like ``vertexai`` matches the query ``vertex ai``.
    """
    n = _canon_tokens(needle)
    h = _canon_tokens(haystack)
    if not n:
        return False
    if len(n) <= len(h):
        for i in range(len(h) - len(n) + 1):
            if h[i : i + len(n)] == n:
                return True
    # Concatenated-form fallback (handles missing separators in file names).
    if "".join(n) == "".join(h):
        return True
    return False


def _best_token_match(q_tokens: list[str], index: dict[str, AssetEntry]) -> AssetEntry | None:
    """Return the best whole-token subsequence match, or None.

    A candidate qualifies when the query tokens form a contiguous whole-token run
    inside the candidate slug, or the candidate slug's tokens form such a run
    inside the query. Requires at least two shared tokens, or a single token of
    length >= 4, to avoid trivial matches. Prefers SVG, then the fewest extra
    tokens, then the shortest slug for determinism.
    """
    if not q_tokens:
        return None
    q_canon = _canon_tokens(q_tokens)
    q_concat = "".join(q_canon)
    strong_single = len(q_tokens) == 1 and len(q_tokens[0]) >= 4
    candidates: list[AssetEntry] = []
    for slug, entry in index.items():
        c_tokens = [t for t in slug.split("-") if t]
        c_concat = "".join(_canon_tokens(c_tokens))
        concat_equal = q_concat == c_concat
        if (
            concat_equal
            or _tokens_are_contiguous_run(q_tokens, c_tokens)
            or _tokens_are_contiguous_run(c_tokens, q_tokens)
        ):
            shared = min(len(q_tokens), len(c_tokens))
            if concat_equal or shared >= 2 or strong_single:
                candidates.append(entry)
    if not candidates:
        return None
    candidates.sort(
        key=lambda e: (
            e.ext != ".svg",
            abs(len(e.slug.split("-")) - len(q_tokens)),
            len(e.slug),
            # v1.6.1: a final total-order key. Without it two equally good
            # candidates kept the index's insertion order, i.e. the directory
            # walk order of whichever machine built the index.
            e.slug,
        )
    )
    return candidates[0]


def resolve_asset(
    provider: str,
    service_name: str,
    index: dict[str, AssetEntry] | None = None,
) -> ResolvedAsset:
    """Resolve ``service_name`` for ``provider`` to the best available icon.

    Resolution order (deterministic):

    1. a curated **built-in stencil** id, when the vendor-stripped slug is known;
    2. an **official asset file** from ``index`` (exact slug, then substring);
    3. **unresolved**, when nothing matches — the caller must supply an asset.

    For ``oci`` (a shape library, not per-service files), a non-built-in match
    resolves to the OCI draw.io library note rather than a file path.
    """
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}")

    slug = normalize_slug(service_name, strip_vendor=True)

    builtin = _BUILTIN_STENCILS.get(provider, {}).get(slug)
    if builtin:
        return ResolvedAsset(
            provider=provider,
            query=service_name,
            source="builtin",
            stencil=builtin,
            note="matched curated built-in stencil",
        )

    if index:
        # An exact slug claimed by more than one distinct service is ambiguous:
        # return unresolved with the candidate list rather than the arbitrary
        # winner the index happened to keep, so the caller decides (R6.7).
        ambiguous = getattr(index, "ambiguous", {})
        candidates = ambiguous.get(slug)
        if candidates:
            return ResolvedAsset(
                provider=provider,
                query=service_name,
                source="unresolved",
                candidates=tuple(candidates),
                note=(
                    f"ambiguous slug {slug!r}: {len(candidates)} distinct services "
                    f"({', '.join(candidates)}); choose one explicitly"
                ),
            )
        exact = index.get(slug)
        if exact is not None:
            return ResolvedAsset(
                provider=provider,
                query=service_name,
                source="official-asset",
                asset_path=exact.path,
                ext=exact.ext,
                note=f"official {exact.ext} for {exact.display_name!r}",
            )
        # Token-subsequence match: the query tokens must all appear, in order, as
        # a contiguous run of whole tokens in the candidate slug (or vice versa).
        # This avoids 1–2 character false positives like "a" matching "azure-a".
        q_tokens = [t for t in slug.split("-") if t]
        best = _best_token_match(q_tokens, index)
        if best is not None:
            return ResolvedAsset(
                provider=provider,
                query=service_name,
                source="official-asset",
                asset_path=best.path,
                ext=best.ext,
                note=f"nearest official asset {best.display_name!r}",
            )

    if provider == "oci":
        return ResolvedAsset(
            provider=provider,
            query=service_name,
            source="official-asset",
            asset_path="OCI Style Guide for Drawio/OCI Library.xml",
            ext=".xml",
            note="embed the OCI stencil (shape=stencil(...) glyph decoded from OCI Library.xml; no mxgraph.oci.* namespace)",
        )

    return ResolvedAsset(
        provider=provider,
        query=service_name,
        source="unresolved",
        note="no built-in stencil and no official asset found; supply an icon",
    )


# ---------------------------------------------------------------------------
# Index build / serialization
# ---------------------------------------------------------------------------


def build_index(pack_roots: dict[str, str]) -> dict[str, dict[str, AssetEntry]]:
    """Index several providers at once.

    ``pack_roots`` maps provider -> unpacked pack directory. Providers absent
    from the mapping are skipped. Returns provider -> {slug -> AssetEntry}.
    """
    out: dict[str, dict[str, AssetEntry]] = {}
    for provider, root in pack_roots.items():
        out[provider] = index_provider(provider, root)
    return out


def index_to_json(index: dict[str, dict[str, AssetEntry]]) -> str:
    """Serialize a built index to a stable, sorted JSON manifest string."""
    payload = {
        provider: {slug: asdict(entry) for slug, entry in sorted(entries.items())}
        for provider, entries in sorted(index.items())
    }
    return json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------------------
# Neutral-role resolution → committed icon-index.json (v1.3.x)
# ---------------------------------------------------------------------------
#
# A diagram *role* (how a node is drawn) is a superset of the nine neutral
# resource types: it adds presentation-only roles (cdn, dns, waf, lb, cache, …).
# mappings/roles.yaml declares, per role and provider, the service ``query`` to
# resolve against the indexed official pack — plus, for GCP, an optional
# ``gcp_category`` used when a service has no dedicated product icon (Google's
# product-first / category-fallback convention). build_icon_index() resolves
# every role against the packs and writes a committed, deterministic
# icon-index.json so generators and CI resolve/verify without the packs present.

# roles.yaml is a bundled data file. Resolve it through the shared repo →
# bundled-package-payload → CWD helper so build_icon_index works on a pip/Power
# install where ``parents[2]`` is NOT the repo root (v1.5.1). A bare
# ``parents[2]`` here silently missed the file in a repo-less install and the
# builder fell back to whatever ``mappings/roles.yaml`` happened to be in the CWD.
ROLES_PATH = resolve_bundled_dir("mappings") / "roles.yaml"

# Where each provider's pack unpacks under the asset root, and the on-disk path
# prefix a resolved file lives under (matches what the diagram generators emit).
# GCP resolves against two packs (core products first, then categories).
_PACK_PREFIX = {
    "aws": "assets/vendor/aws-icons",
    "azure": "assets/vendor/azure-icons",
    "gcp-core": "assets/vendor/gcp-core",
    "gcp-category": "assets/vendor/gcp-category",
    "oci": "assets/vendor/oci-stencils",
}


@dataclass
class ResolvedRoleIcon:
    """One role's resolved icon for one provider (an entry in icon-index.json)."""

    role: str
    provider: str
    source: str  # "product" | "category" | "stencil" | "builtin" | "bundled" | "unresolved"
    ref: str = ""  # file path (image providers), "<manifest>#slug" (oci), or stencil id
    display_name: str = ""
    note: str = ""


def _prefixed(pack_key: str, entry: AssetEntry) -> str:
    """Return the repo-relative icon reference for a resolved AssetEntry."""
    prefix = _PACK_PREFIX.get(pack_key, f"assets/vendor/{pack_key}")
    if entry.ext == ".stencil":
        return entry.path  # already an "assets/vendor/oci-stencils/...#slug" ref
    return f"{prefix}/{entry.path}"


def resolve_role_icon(
    role: str,
    provider: str,
    spec: dict[str, str],
    pack_indexes: dict[str, dict[str, AssetEntry]],
) -> ResolvedRoleIcon:
    """Resolve one role for one provider against the indexed packs.

    ``spec`` is the role's per-provider entry from ``roles.yaml`` (keys such as
    ``aws``, ``azure``, ``gcp``, ``gcp_category``, ``oci``). ``pack_indexes`` maps
    a pack key (``aws``/``azure``/``gcp-core``/``gcp-category``/``oci``) to its
    slug index. GCP is product-first (``gcp`` query against ``gcp-core``), then
    category-fallback (``gcp_category`` against ``gcp-category``)."""
    resolved = _resolve_role_in_packs(role, provider, spec, pack_indexes)
    if resolved.source == "unresolved" and spec.get("asset"):
        # 1.10.12: a provider-neutral role (``education``) carries no vendor
        # query; it points at an engine-bundled asset (``rule_engine.
        # engine_assets``) that every provider draws the same way.
        return ResolvedRoleIcon(
            role,
            provider,
            "bundled",
            str(spec["asset"]),
            str(spec.get("display_name") or ""),
            "engine-bundled neutral asset",
        )
    return resolved


def _resolve_role_in_packs(
    role: str,
    provider: str,
    spec: dict[str, str],
    pack_indexes: dict[str, dict[str, AssetEntry]],
) -> ResolvedRoleIcon:
    """Resolve one role for one provider against the vendor packs only."""
    if provider == "gcp":
        # product-first
        prod_q = spec.get("gcp")
        if prod_q:
            hit = _resolve_in(prod_q, pack_indexes.get("gcp-core", {}))
            if hit is not None:
                return ResolvedRoleIcon(
                    role,
                    "gcp",
                    "product",
                    _prefixed("gcp-core", hit),
                    hit.display_name,
                    "flagship product icon",
                )
        cat = spec.get("gcp_category")
        if cat:
            hit = _resolve_in(cat, pack_indexes.get("gcp-category", {}))
            if hit is not None:
                return ResolvedRoleIcon(
                    role,
                    "gcp",
                    "category",
                    _prefixed("gcp-category", hit),
                    hit.display_name,
                    f"category icon ({cat}) — no product glyph",
                )
        return ResolvedRoleIcon(role, "gcp", "unresolved", note="no gcp product or category match")

    query = spec.get(provider)
    if not query:
        return ResolvedRoleIcon(role, provider, "unresolved", note="no query declared")
    hit = _resolve_in(query, pack_indexes.get(provider, {}))
    if hit is None:
        return ResolvedRoleIcon(role, provider, "unresolved", note=f"no pack match for {query!r}")
    source = "stencil" if provider == "oci" else "product"
    return ResolvedRoleIcon(
        role, provider, source, _prefixed(provider, hit), hit.display_name, f"resolved {query!r}"
    )


def _resolve_in(query: str, index: dict[str, AssetEntry]) -> AssetEntry | None:
    """Resolve a service query within one pack index.

    Order: (1) the query verbatim as a literal slug key (OCI queries in
    roles.yaml are already the library slugs, e.g. ``virtual-cloud-network-vcn``);
    (2) the vendor-stripped normalized slug; (3) a whole-token subsequence match."""
    if not index:
        return None
    literal = index.get(query)
    if literal is not None:
        return literal
    # Try both the vendor-stripped and the full normalized slug (some pack slugs
    # keep the vendor word packed in, e.g. GCP "Cloud SQL" -> slug "cloudsql",
    # which vendor-stripping to "sql" would miss).
    for strip in (True, False):
        slug = normalize_slug(query, strip_vendor=strip)
        exact = index.get(slug)
        if exact is not None:
            return exact
        best = _best_token_match([t for t in slug.split("-") if t], index)
        if best is not None:
            return best
    return None


def build_icon_index(
    pack_roots: dict[str, str],
    roles_path: Path | None = None,
    full_packs: bool = False,
    pack_pins: dict[str, str] | None = None,
) -> dict[str, object]:
    """Build the committed icon-index payload: ``packs`` + ``roles`` layers.

    ``pack_roots`` maps a pack key (``aws``/``azure``/``gcp-core``/``gcp-category``
    /``oci``) to its unpacked directory (or, for OCI, the stencils.json / its
    folder). ``pack_pins`` maps the same pack key to the pack's verified
    ``sha256`` (from ``asset-sources.yaml``); each provider's ``pack_summary``
    records that digest (R6.4), taken from the verified pin rather than
    recomputed from the unpacked tree. A missing/empty pin is recorded as ``""``.
    Returns ``{"version", "pack_summary": {provider: {count, sha256}}, "roles":
    {role: {provider: resolved}}}`` (plus ``packs`` when ``full_packs``), ready to
    serialize deterministically."""
    pins = dict(pack_pins or {})

    # Index each pack. GCP is two packs; the others map key==provider.
    pack_indexes: dict[str, dict[str, AssetEntry]] = {}
    # Per-provider pack digest, taken from the verified pin (never recomputed).
    # GCP's two packs map to one provider; the first pack key with a non-empty
    # pin wins, so the summary carries a stable digest for the merged view.
    provider_sha: dict[str, str] = {}
    for key, root in pack_roots.items():
        provider = "gcp" if key.startswith("gcp") else key
        pack_indexes[key] = index_provider(provider, root)
        digest = str(pins.get(key, "") or "")
        if digest and not provider_sha.get(provider):
            provider_sha[provider] = digest
        provider_sha.setdefault(provider, "")

    # A per-provider "packs" view (gcp merges core+category for reference).
    packs_view: dict[str, dict[str, AssetEntry]] = {}
    for key, idx in pack_indexes.items():
        provider = "gcp" if key.startswith("gcp") else key
        packs_view.setdefault(provider, {}).update(idx)

    # One merged mapping tree (1.10.12): the bundled roles.yaml (or the
    # explicit ``roles_path``) with every ``mappings/local/roles.yaml`` overlay
    # merged per role, so a workspace role reaches the committed index.
    roles_cfg = load_roles(roles_path=Path(roles_path) if roles_path else None)
    roles = (roles_cfg or {}).get("roles", {}) or {}

    resolved_roles: dict[str, dict[str, dict[str, str]]] = {}
    for role, spec in roles.items():
        per_provider: dict[str, dict[str, str]] = {}
        for provider in ("aws", "azure", "gcp", "oci"):
            r = resolve_role_icon(role, provider, spec or {}, pack_indexes)
            per_provider[provider] = {
                "source": r.source,
                "ref": r.ref,
                "display_name": r.display_name,
                "note": r.note,
            }
        resolved_roles[role] = per_provider

    payload = {
        "version": 1,
        # Lightweight, committed-friendly pack summary (per-provider slug count +
        # a stable sample), NOT the full ~2000-entry dump — the committed index
        # exists to drive role→icon resolution and CI verification, and the full
        # pack tables are re-derivable on demand. Pass ``full_packs=True`` (or the
        # CLI ``--full``) to embed the complete per-slug tables when needed.
        "pack_summary": {
            provider: {"count": len(entries), "sha256": provider_sha.get(provider, "")}
            for provider, entries in sorted(packs_view.items())
        },
        "roles": {r: resolved_roles[r] for r in sorted(resolved_roles)},
    }
    if full_packs:
        payload["packs"] = {
            provider: {slug: asdict(e) for slug, e in sorted(entries.items())}
            for provider, entries in sorted(packs_view.items())
        }
    return payload


def icon_index_to_json(payload: dict[str, object]) -> str:
    """Serialize the icon-index payload to stable, sorted JSON."""
    return json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------------------
# Render -> index bridge (1.11.0 WS10, Requirement 9.5 / 9.6)
# ---------------------------------------------------------------------------
#
# The generation path (icon_resolver.resolve_icon) reads only the curated
# mappings/<provider>-icons.yaml. A role that is not in that table raises
# UnresolvedTypeError and the draw fails. WS10 adds a SAFETY NET: before failing,
# consult the per-slug asset index for an EXACT-name match and synthesise an
# ``image=<official file>`` style from it. The match is exact-slug ONLY — never a
# token/substring near-match — so the bridge can only ever draw the service the
# author actually named, never a look-alike (Req 9.6). When no exact asset is
# found the bridge returns None and the resolver stays fail-honest.

#: Provider -> ordered pack keys to try for an exact-slug asset (GCP is
#: product-first then category, mirroring resolve_role_icon). OCI is a shape
#: library, not per-service files, so it has no file-bridge.
_BRIDGE_PACKS: dict[str, tuple] = {
    "aws": ("aws",),
    "azure": ("azure",),
    "gcp": ("gcp-core", "gcp-category"),
}


def _committed_packs() -> dict[str, dict[str, dict]]:
    """Read the per-slug ``packs`` table from the committed icon-index.json, if
    it was built with ``full_packs=True`` (Req 10.1). Returns ``{}`` when the
    index is absent or carries no per-slug table (then the bridge falls back to
    an on-disk pack index). Never raises."""
    path = resolve_bundled_dir("mappings") / "icon-index.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    packs = data.get("packs") if isinstance(data, dict) else None
    return packs if isinstance(packs, dict) else {}


def _exact_asset(pack_key: str, slug: str) -> AssetEntry | None:
    """Return the EXACT-slug :class:`AssetEntry` for ``slug`` in ``pack_key``,
    or ``None``. Tries the committed per-slug table first, then an on-disk pack
    index. Never a token/substring match — exact slug only (Req 9.6)."""
    committed = _committed_packs().get(pack_key)
    if isinstance(committed, dict):
        raw = committed.get(slug)
        if isinstance(raw, dict):
            try:
                return AssetEntry(**raw)
            except TypeError:
                return None
        return None
    # Fallback: build the pack index from disk (packs may be absent in a
    # repo-less install, in which case there is nothing to bridge against).
    rel = _PACK_PREFIX.get(pack_key)
    if not rel:
        return None
    root = Path.cwd() / rel
    try:
        index = index_provider(pack_key, str(root))
    except (FileNotFoundError, OSError, ValueError):
        return None
    entry = index.get(slug)
    return entry if isinstance(entry, AssetEntry) else None


def bridge_resolve_style(resource_type: str, provider: str) -> dict[str, str] | None:
    """EXACT-name render->index bridge (Req 9.5/9.6), or ``None`` fail-honest.

    Called by :func:`icon_resolver.resolve_icon` when the curated mapping has no
    entry for ``resource_type``. Resolves the type's slug against the provider's
    per-slug asset index (committed full-packs table, else an on-disk pack) by
    EXACT slug only, and synthesises an ``image=<official file>`` draw.io style
    from the matched asset. Returns ``{style_string, brand_hex, icon_source}``
    on an exact hit, else ``None`` — the resolver then raises
    ``UnresolvedTypeError`` unchanged. Never substitutes a look-alike."""
    from rule_engine.constants import BRAND_HEX

    pack_keys = _BRIDGE_PACKS.get(provider)
    if not pack_keys:
        return None  # oci is a shape library; no per-service file bridge
    slug = normalize_slug(resource_type, strip_vendor=True)
    if not slug:
        return None
    for pack_key in pack_keys:
        entry = _exact_asset(pack_key, slug)
        if entry is None:
            continue
        ref = _prefixed(pack_key, entry)
        brand = BRAND_HEX.get(provider, "#000000")
        style = (
            "image;html=1;aspect=fixed;points=[];align=center;"
            "verticalLabelPosition=bottom;verticalAlign=top;fontSize=12;"
            f"image={ref}"
        )
        return {"style_string": style, "brand_hex": brand, "icon_source": "custom"}
    return None


__all__ = [
    "PROVIDERS",
    "AssetEntry",
    "AssetIndex",
    "ResolvedAsset",
    "ResolvedRoleIcon",
    "normalize_slug",
    "index_provider",
    "resolve_asset",
    "resolve_role_icon",
    "bridge_resolve_style",
    "build_index",
    "build_icon_index",
    "index_to_json",
    "icon_index_to_json",
    "ROLES_PATH",
]
