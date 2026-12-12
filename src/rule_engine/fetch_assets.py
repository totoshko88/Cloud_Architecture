"""Fetch & unpack official provider icon asset packs, and extract OCI stencils.

This is the installed-package form of the on-demand asset fetcher described in
the ``asset-packs.md`` steering document. It reads ``mappings/asset-sources.yaml``
(the single source of truth for pack URLs and layouts) **from a working root you
pass in**, downloads each provider's official pack, unpacks it into that root's
git-ignored asset directory, and — for OCI, whose shapes ship as a draw.io
``<mxlibrary>`` rather than per-service files — decodes that library into a
per-title JSON of ready-to-embed stencil XML.

Why it lives in the package (not only ``scripts/``)
---------------------------------------------------
Icons are materialized on demand and never committed (``/assets/`` is
git-ignored). A user who installs the engine (via pip or the Kiro Power) has the
``rule_engine`` package but may not have the repo's ``scripts/`` directory. So the
fetch logic must be importable from the package and operate on an **arbitrary
target workspace root**, so ``rule-engine-init --with-assets`` can materialize the
GCP/OCI icon files in a fresh workspace. ``scripts/fetch_assets.py`` remains as a
thin wrapper for the repo's own build.

Rules act per the mapping: URLs and layouts live in data (the YAML), never in core
code. Nothing downloaded here is committed; the asset root is ignored by git.

Exit codes: 0 success; 2 usage/config error; 1 one or more providers failed.
"""

from __future__ import annotations

import argparse
import binascii
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TypeVar

import yaml

# The draw.io payload decoder lives in drawio_model (the single XML parser owns
# decompression); it is imported back here under the historical private name so
# the OCI <mxlibrary> extraction below keeps working unchanged.
from rule_engine.drawio_model import decode_compressed as _decode_drawio_payload

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


def default_root() -> Path:
    """The engine repo root (this file is src/rule_engine/fetch_assets.py)."""
    return Path(__file__).resolve().parents[2]


def _sources_path(root: Path) -> Path:
    return root / "mappings" / "asset-sources.yaml"


# ---------------------------------------------------------------------------
# Pinning & secure download errors
# ---------------------------------------------------------------------------


class PackPinError(RuntimeError):
    """A pack's downloaded bytes do not match its pinned ``sha256``/``size``.

    Also raised when a provider has no pin at all: verification cannot proceed
    without a Pack_Pin, so the fetch is refused (R6.1).
    """

    def __init__(self, provider: str, expected: Any, actual: Any) -> None:
        self.provider = provider
        self.expected = expected
        self.actual = actual
        super().__init__(f"{provider}: pack pin mismatch: expected {expected}, got {actual}")


class InsecureURLError(RuntimeError):
    """A pack URL — the initial request or any redirect — is not HTTPS (R6.2)."""

    def __init__(self, url: str) -> None:
        self.url = url
        super().__init__(f"refusing non-HTTPS URL: {url}")


# ---------------------------------------------------------------------------
# HTTPS-only opener (injectable for tests)
# ---------------------------------------------------------------------------


class _HTTPSOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """A redirect handler that refuses to follow a non-HTTPS ``Location``.

    ``redirect_request`` is called for every 301/302/303/307 hop, so this
    enforces HTTPS at *every* redirect step, not just the initial URL (R6.2).
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise InsecureURLError(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _https_opener() -> urllib.request.OpenerDirector:
    """An opener that follows redirects but rejects any non-HTTPS hop (R6.2)."""
    return urllib.request.build_opener(_HTTPSOnlyRedirectHandler())


# The opener used by ``_download_verified``; injectable so tests can supply a
# fake that serves bytes from a fixture without any network access.
def default_opener() -> urllib.request.OpenerDirector:
    return _https_opener()


# ---------------------------------------------------------------------------
# Bounded retry for transient network failures
# ---------------------------------------------------------------------------

# 4 attempts, deterministic exponential backoff (no jitter): sleeps of 5s, 15s,
# 45s between them, 65s of waiting in the worst case (a CDN blip lasting a few
# seconds failed three CI jobs in a row at the former 2s/4s/8s schedule). Pins, hash checks and the
# HTTPS-only rule are untouched: only the transfer itself is retried.
RETRY_ATTEMPTS = 4
RETRY_BASE_DELAY = 5.0

_T = TypeVar("_T")


def _is_transient(exc: BaseException) -> bool:
    """True for a network failure worth another attempt.

    HTTP 5xx and 429 retry; every other HTTP status (404, 403, ...) does not.
    Integrity (``PackPinError``) and HTTPS (``InsecureURLError``) failures are
    ``RuntimeError`` and never retry.
    """
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500 or exc.code == 429
    return isinstance(
        exc,
        urllib.error.URLError
        | ConnectionError
        | TimeoutError
        | socket.gaierror
        | ssl.SSLError
        | http.client.HTTPException,
    )


def _with_retry(
    attempt: Callable[[], _T],
    *,
    provider: str,
    attempts: int = RETRY_ATTEMPTS,
    sleep: Callable[[float], None] = time.sleep,
) -> _T:
    """Run ``attempt`` up to ``attempts`` times on transient errors.

    The last error is re-raised unchanged, so the final failure message is the
    one the caller always printed.
    """
    for n in range(1, attempts + 1):
        try:
            return attempt()
        except Exception as exc:
            if n >= attempts or not _is_transient(exc):
                raise
            delay = RETRY_BASE_DELAY * 3 ** (n - 1)
            print(
                f"  [{provider}] transient error, retrying (attempt {n}/{attempts} failed, "
                f"waiting {delay:g}s): {exc}",
                file=sys.stderr,
            )
            sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


# ---------------------------------------------------------------------------
# Download / unpack
# ---------------------------------------------------------------------------


def _pin_for(provider: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Return the ``{sha256, size}`` Pack_Pin for a provider, or refuse.

    A provider whose ``sha256``/``size`` keys are absent or empty has no pin;
    verification is impossible, so the fetch is refused with a message pointing
    at the ``--update-pins`` command (task 14.6) that creates the first pins.
    """
    sha256 = spec.get("sha256")
    size = spec.get("size")
    if not sha256 or size in (None, ""):
        raise PackPinError(
            provider,
            "a sha256+size pin (run `rule-engine-build-icon-sets --update-pins`)",
            "no pin",
        )
    return {"sha256": str(sha256).lower(), "size": int(size)}


def _hash_file(path: Path) -> tuple[str, int]:
    """Return ``(sha256_hex, byte_count)`` for ``path`` (streamed)."""
    h = hashlib.sha256()
    n = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 16)
            if not chunk:
                break
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def _download_verified(
    url: str,
    pin: dict[str, Any],
    cache_dir: Path,
    *,
    provider: str = "?",
    opener: urllib.request.OpenerDirector | None = None,
    timeout: int = 120,
    attempts: int = RETRY_ATTEMPTS,
    sleep: Callable[[float], None] = time.sleep,
) -> Path:
    """Download ``url``, verify against ``pin``, and land it at ``<sha256>.zip``.

    The download streams into a ``NamedTemporaryFile`` inside ``cache_dir`` while
    the sha256 and byte count are computed on the fly. On a size or digest
    mismatch the temp file is removed and ``PackPinError`` is raised; on success
    the temp file is atomically ``os.replace``-d to ``cache_dir/<sha256>.zip``
    (R6.3). A pack already cached under its digest name is re-hashed before reuse
    (a corrupted cache never reaches the index). Legacy ``<key>.zip`` cache names
    are ignored.
    """
    # Enforce HTTPS on the initial URL up front — a non-HTTPS source is refused
    # even if a matching digest happens to sit in the cache (R6.2).
    if urllib.parse.urlsplit(url).scheme != "https":
        raise InsecureURLError(url)

    cache_dir.mkdir(parents=True, exist_ok=True)
    expected_sha = pin["sha256"]
    expected_size = pin["size"]

    cached = cache_dir / f"{expected_sha}.zip"
    if cached.is_file():
        sha, size = _hash_file(cached)
        if sha == expected_sha and size == expected_size:
            return cached
        # Corrupt cache entry — drop it and re-download.
        cached.unlink()

    op = opener or default_opener()
    req = urllib.request.Request(url, headers={"User-Agent": "rule-engine-asset-fetcher"})
    tmp = tempfile.NamedTemporaryFile(dir=cache_dir, suffix=".part", delete=False)  # noqa: SIM115
    tmp_path = Path(tmp.name)

    def _stream() -> tuple[Any, int]:
        # Each attempt restarts from an empty temp file and a fresh digest.
        tmp.seek(0)
        tmp.truncate()
        h = hashlib.sha256()
        n = 0
        with op.open(req, timeout=timeout) as resp:
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                h.update(chunk)
                n += len(chunk)
                tmp.write(chunk)
        return h, n

    try:
        h, size = _with_retry(_stream, provider=provider, attempts=attempts, sleep=sleep)
        tmp.close()
        actual_sha = h.hexdigest()
        if size != expected_size or actual_sha != expected_sha:
            raise PackPinError(
                provider,
                {"sha256": expected_sha, "size": expected_size},
                {"sha256": actual_sha, "size": size},
            )
        dest = cache_dir / f"{expected_sha}.zip"
        os.replace(tmp_path, dest)
        return dest
    finally:
        if not tmp.closed:
            tmp.close()
        if tmp_path.exists():
            tmp_path.unlink()


def _download_no_pin(
    url: str,
    cache_dir: Path,
    *,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: int = 120,
    attempts: int = RETRY_ATTEMPTS,
    sleep: Callable[[float], None] = time.sleep,
) -> Path:
    """Download ``url`` over HTTPS with **no** pin to verify against.

    This is the primitive behind ``rule-engine-build-icon-sets --update-pins``:
    a pin does not exist yet (it is what the command is about to compute), so the
    bytes are downloaded, streamed to a temp file in ``cache_dir``, and returned
    for the caller to ``_hash_file``. HTTPS is still enforced on the initial URL
    and on every redirect hop (R6.2) — the injectable ``opener`` (default the
    HTTPS-only opener) owns the redirect refusal. The file lands at
    ``cache_dir/download-<rand>.zip`` and the caller is responsible for its
    lifetime (``--update-pins`` uses a ``TemporaryDirectory``).
    """
    if urllib.parse.urlsplit(url).scheme != "https":
        raise InsecureURLError(url)
    cache_dir.mkdir(parents=True, exist_ok=True)
    op = opener or default_opener()
    req = urllib.request.Request(url, headers={"User-Agent": "rule-engine-asset-fetcher"})
    tmp = tempfile.NamedTemporaryFile(  # noqa: SIM115
        dir=cache_dir, prefix="download-", suffix=".zip", delete=False
    )
    tmp_path = Path(tmp.name)

    def _stream() -> None:
        tmp.seek(0)
        tmp.truncate()
        with op.open(req, timeout=timeout) as resp:
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                tmp.write(chunk)

    try:
        _with_retry(_stream, provider="update-pins", attempts=attempts, sleep=sleep)
        tmp.close()
        return tmp_path
    except BaseException:
        if not tmp.closed:
            tmp.close()
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _unpack_fresh(zip_path: Path, out_dir: Path) -> int:
    """Unpack ``zip_path`` into a fresh ``out_dir``, replacing any prior contents.

    Extraction goes into a hidden sibling staging directory
    (``.<name>.staging-<rand>``) using the same zip-slip guard as ``_unpack``.
    Only on a clean extraction is the staging directory swapped into place: the
    existing ``out_dir`` (if any) is renamed to ``.<name>.old-<rand>``, the
    staging directory is ``os.replace``-d onto ``out_dir``, and the old copy is
    removed. This guarantees that files from an earlier pack version cannot
    survive in ``out_dir`` and reach the index (R6.3).
    """
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(4)
    staging = out_dir.with_name(f".{out_dir.name}.staging-{token}")
    old = out_dir.with_name(f".{out_dir.name}.old-{token}")
    if staging.exists():
        shutil.rmtree(staging)
    try:
        count = _unpack(zip_path, staging)
        if out_dir.exists():
            os.replace(out_dir, old)
        os.replace(staging, out_dir)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
    return count


def _is_within(root: Path, target: Path) -> bool:
    """True iff ``target`` is ``root`` or lies under it (zip/tar-slip guard)."""
    return root == target or root in target.parents


def _unpack(archive_path: Path, out_dir: Path) -> int:
    """Unpack ``archive_path`` into ``out_dir``, skipping mac cruft. Returns file count.

    Supports both a **ZIP** (``PK\\x03\\x04``) and a **gzip tarball**
    (``\\x1f\\x8b`` magic — ``.tar.gz`` / ``.tgz``), dispatched by the leading
    magic bytes rather than the file name, because a verified download is cached
    under a digest name with no real extension. The AWS/Azure/GCP packs are ZIPs;
    the Kubernetes community pack is a ``codeload`` git-archive ``tar.gz`` and the
    opensource Simple Icons pack is an npm ``.tgz`` — both gzip tarballs.

    Rejects any entry whose resolved path escapes ``out_dir`` (zip/tar-slip), so a
    tampered or malicious pack cannot write outside the asset root.

    The archive is opened and its type validated BEFORE ``out_dir`` is created
    (v1.6.1): a download that is neither a zip nor a gzip tarball (an HTML error
    page, a truncated file) used to leave an empty pack directory behind, which
    the icon-index check then read as a present-but-stale pack instead of a
    missing one.
    """
    with open(archive_path, "rb") as fh:
        magic = fh.read(4)
    if magic[:2] == b"PK":  # ZIP (local-file PK\x03\x04 or empty-archive PK\x05\x06)
        return _unpack_zip(archive_path, out_dir)
    if magic[:2] == b"\x1f\x8b":  # gzip (.tar.gz / .tgz)
        return _unpack_tar(archive_path, out_dir)
    raise ValueError(f"{archive_path}: not a ZIP or gzip tarball (magic {magic!r})")


def _unpack_zip(zip_path: Path, out_dir: Path) -> int:
    """Unpack a ZIP into ``out_dir``, skipping mac cruft, with a zip-slip guard."""
    with zipfile.ZipFile(zip_path) as zf:
        out_dir.mkdir(parents=True, exist_ok=True)
        root = out_dir.resolve()
        count = 0
        for name in zf.namelist():
            if "__MACOSX" in name or name.endswith(".DS_Store") or name.endswith("/"):
                continue
            target = (out_dir / name).resolve()
            if not _is_within(root, target):
                raise ValueError(f"{zip_path}: entry {name!r} escapes {out_dir}")
            zf.extract(name, out_dir)
            count += 1
    return count


def _unpack_tar(tar_path: Path, out_dir: Path) -> int:
    """Unpack a gzip tarball into ``out_dir``, skipping mac cruft, tar-slip guarded.

    Only regular files are extracted (directories are implied, symlinks/devices
    are skipped — a vendor icon pack carries none and a symlink is an escape
    vector). Each member's resolved path is checked against ``out_dir`` before
    extraction, the same guarantee ``_unpack_zip`` gives.
    """
    with tarfile.open(tar_path, mode="r:gz") as tf:
        out_dir.mkdir(parents=True, exist_ok=True)
        root = out_dir.resolve()
        count = 0
        members = tf.getmembers()
        # Strip a single common top-level directory ONLY when it is a git-archive
        # wrapper (``<repo>-<40-hex-sha>/``, as codeload.github.com emits). The
        # mappings reference the k8s icons at the pack root (``k8s-icons/icons/
        # svg/...``), so that wrapper must go — matching the ``# after the
        # tarball's top-level <...>/ dir is stripped`` contract. An npm tarball's
        # ``package/`` wrapper is deliberately NOT stripped: the opensource pack's
        # colorizer reads it at ``package/icons/<slug>.svg``, and the mappings
        # reference the colorized OUTPUT, not the raw tree.
        import re as _re

        file_names = [m.name for m in members if m.isfile()]
        strip_prefix = ""
        if file_names:
            first_parts = file_names[0].split("/")
            if len(first_parts) > 1:
                cand = first_parts[0]
                if _re.fullmatch(r"[A-Za-z0-9._-]+-[0-9a-f]{40}", cand) and all(
                    n.startswith(cand + "/") for n in file_names
                ):
                    strip_prefix = cand + "/"
        for member in members:
            name = member.name
            if not member.isfile():
                continue
            if "__MACOSX" in name or name.endswith(".DS_Store"):
                continue
            rel = (
                name[len(strip_prefix) :]
                if strip_prefix and name.startswith(strip_prefix)
                else name
            )
            if not rel:
                continue
            target = (out_dir / rel).resolve()
            if not _is_within(root, target):
                raise ValueError(f"{tar_path}: entry {name!r} escapes {out_dir}")
            # Flatten any member mode bits that are not a plain file read/write;
            # extract the file content only, never a special node.
            fileobj = tf.extractfile(member)
            if fileobj is None:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "wb") as out:
                shutil.copyfileobj(fileobj, out)
            count += 1
    return count


# ---------------------------------------------------------------------------
# OCI stencil extraction (draw.io <mxlibrary>)
# ---------------------------------------------------------------------------


def _slugify(title: str) -> str:
    """OCI library title -> slug, e.g. 'Compute - Functions' -> 'functions'."""
    core = title.split(" - ", 1)[-1] if " - " in title else title
    core = core.lower()
    core = re.sub(r"[^a-z0-9]+", "-", core).strip("-")
    return core


def extract_oci_stencils(library_xml: Path) -> dict[str, dict[str, Any]]:
    """Decode an OCI ``OCI Library.xml`` into ``slug -> {title, w, h, xml}``.

    ``xml`` is the decoded ``<mxGraphModel>`` group for the shape, ready to embed
    as child cells (so it renders without the library installed).
    """
    text = library_xml.read_text(encoding="utf-8")
    m = re.search(r"<mxlibrary>(.*)</mxlibrary>", text, re.S)
    if not m:
        raise ValueError(f"{library_xml} is not a draw.io <mxlibrary>")
    entries = json.loads(m.group(1))
    out: dict[str, dict[str, Any]] = {}
    for entry in entries:
        title = entry.get("title") or ""
        payload = entry.get("xml")
        if not title or not payload:
            continue
        slug = _slugify(title)
        if not slug:
            continue
        try:
            decoded = _decode_drawio_payload(payload)
        except (ValueError, zlib.error, binascii.Error):
            continue
        out.setdefault(
            slug,
            {
                "title": title,
                "w": entry.get("w"),
                "h": entry.get("h"),
                "xml": decoded,
            },
        )
    return out


_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def colorize_opensource_icons(
    pack_root: Path,
    out_dir: Path,
    curated: Sequence[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Colorize curated monochrome Simple Icons silhouettes to their brand hex.

    Simple Icons ships every brand as a **monochrome single-fill** silhouette
    (black path, no colour) under CC0 — but each *mark* remains its brand's
    trademark. We therefore (a) copy only a **curated** subset (never the whole
    3000-icon pack), (b) inject each brand's own hex as the SVG ``fill`` so a
    node reads in brand colour (e.g. the MongoDB leaf in forest-green
    ``#13AA52``), and (c) write the result into a **git-ignored** derived dir —
    the mark is fetched + colorized locally, exactly like every other vendor
    pack, and is NEVER committed (identification use, not redistribution).

    ``curated`` is the ``opensource`` provider's ``icons`` list from
    ``asset-sources.yaml``: each entry ``{slug, hex, license}``. Returns
    ``{slug -> {src, out, hex, license}}`` for the ones found; a slug missing
    from the pack is skipped with a warning (fail-honest, never a placeholder).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    # Simple Icons npm layout: icons/<slug>.svg (monochrome path, no fill attr).
    icons_dir = pack_root / "icons"
    result: dict[str, dict[str, Any]] = {}
    for item in curated:
        slug = str(item.get("slug") or "").strip()
        hex_ = str(item.get("hex") or "").strip()
        lic = str(item.get("license") or "").strip()
        if not slug or not _HEX_RE.match(hex_):
            continue
        src = icons_dir / f"{slug}.svg"
        if not src.is_file():
            print(f"  [opensource] WARNING: {slug}.svg not in pack", file=sys.stderr)
            continue
        svg = src.read_text(encoding="utf-8")
        # Inject the brand fill on the root <svg> so every unstyled path inherits
        # it (Simple Icons paths carry no own fill). Idempotent: replace an
        # existing fill= on the <svg>, else add one.
        if re.search(r"<svg\b[^>]*\bfill=", svg):
            colored = re.sub(r'(<svg\b[^>]*\bfill=)"[^"]*"', rf'\1"{hex_}"', svg, count=1)
        else:
            colored = re.sub(r"<svg\b", f'<svg fill="{hex_}"', svg, count=1)
        dst = out_dir / f"{slug}.svg"
        dst.write_text(colored, encoding="utf-8")
        result[slug] = {"src": str(src), "out": str(dst), "hex": hex_, "license": lic}
    return result


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def load_sources(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"asset sources config not found: {path}")
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict) or "providers" not in data:
        raise ValueError(f"{path} is not a valid asset-sources config")
    return data


def fetch_provider(
    key: str,
    spec: dict[str, Any],
    asset_root: Path,
    cache_dir: Path,
    *,
    force: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
) -> dict[str, Any]:
    """Fetch and unpack one provider pack; extract OCI stencils when applicable.

    The pack is verified against its pinned ``sha256``/``size`` before it is
    unpacked (R6.1), downloaded HTTPS-only and atomically into a digest-keyed
    cache (R6.2/R6.3), and unpacked into a fresh directory so stale files from an
    earlier pack version cannot survive (R6.3). A provider without a pin is
    refused with a message pointing at ``--update-pins``.
    """
    url = spec["url"]
    unpack_to = spec.get("unpack_to", key)
    out_dir = asset_root / unpack_to

    pin = _pin_for(key, spec)
    cached = cache_dir / f"{pin['sha256']}.zip"
    if not force and cached.is_file():
        print(f"  [{key}] using cached {cached}")
    else:
        print(f"  [{key}] downloading {url}")
    zip_path = _download_verified(url, pin, cache_dir, provider=key, opener=opener)

    n = _unpack_fresh(zip_path, out_dir)
    result: dict[str, Any] = {"provider": key, "files": n, "unpacked": str(out_dir)}

    if spec.get("kind") == "drawio-library":
        lib_rel = spec.get("library_xml")
        lib_path = out_dir / lib_rel if lib_rel else None
        if lib_path and lib_path.is_file():
            stencils = extract_oci_stencils(lib_path)
            stencils_out = asset_root / spec.get("stencils_out", f"{key}-stencils")
            stencils_out.mkdir(parents=True, exist_ok=True)
            manifest = stencils_out / "stencils.json"
            manifest.write_text(
                json.dumps(stencils, indent=2, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            result["stencils"] = len(stencils)
            result["stencils_manifest"] = str(manifest)
            print(f"  [{key}] extracted {len(stencils)} stencils -> {manifest}")
        else:
            print(f"  [{key}] WARNING: library_xml not found at {lib_path}", file=sys.stderr)

    if spec.get("kind") == "simple-icons":
        curated = spec.get("icons") or []
        colorized_out = asset_root / spec.get("colorized_out", f"{key}-colorized")
        # npm tarballs unpack under package/; icons live at package/icons/<slug>.svg.
        pack_root = out_dir / "package" if (out_dir / "package").is_dir() else out_dir
        colored = colorize_opensource_icons(pack_root, colorized_out, curated)
        result["colorized"] = len(colored)
        result["colorized_out"] = str(colorized_out)
        print(f"  [{key}] colorized {len(colored)} brand icons -> {colorized_out}")

    print(f"  [{key}] unpacked {n} files -> {out_dir}")
    return result


def fetch_all(
    root: Path,
    *,
    only: Sequence[str] | None = None,
    asset_root: Path | None = None,
    cache_dir: Path | None = None,
    force: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
) -> list[str]:
    """Fetch every (or ``only``) provider pack into ``root``. Returns failed keys.

    ``root`` is the working workspace root that holds ``mappings/asset-sources.yaml``
    and under which ``assets/vendor`` is materialized. This is what makes the
    fetcher usable in an arbitrary target workspace, not just the engine repo.
    """
    cfg = load_sources(_sources_path(root))
    a_root = asset_root or (root / cfg.get("asset_root", "assets/vendor"))
    if not a_root.is_absolute():
        a_root = root / a_root
    c_dir = cache_dir or (root / ".build-tools" / "asset-cache")
    providers = cfg["providers"]

    keys = list(only) if only else list(providers)
    unknown = [k for k in keys if k not in providers]
    if unknown:
        raise ValueError(f"unknown provider(s): {', '.join(unknown)}")

    print(f"Asset root: {a_root}")
    failures: list[str] = []
    for key in keys:
        try:
            fetch_provider(key, providers[key], a_root, c_dir, force=force, opener=opener)
        except Exception as exc:  # noqa: BLE001 - report and continue
            print(f"  [{key}] FAILED: {exc}", file=sys.stderr)
            failures.append(key)
    return failures


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="rule-engine-fetch-assets",
        description="Download & unpack official provider icon packs "
        "(per mappings/asset-sources.yaml).",
    )
    parser.add_argument(
        "--workspace",
        default=".",
        help="workspace root holding mappings/asset-sources.yaml (default: current directory)",
    )
    parser.add_argument("--root", default=None, help="asset root (overrides config asset_root)")
    parser.add_argument("--cache", default=None, help="ZIP cache directory")
    parser.add_argument(
        "--only", nargs="+", default=None, metavar="PROVIDER", help="fetch only these provider keys"
    )
    parser.add_argument("--force", action="store_true", help="re-download even if cached")
    args = parser.parse_args(argv)

    root = Path(args.workspace).expanduser().resolve()
    try:
        failures = fetch_all(
            root,
            only=args.only,
            asset_root=Path(args.root).expanduser().resolve() if args.root else None,
            cache_dir=Path(args.cache).expanduser().resolve() if args.cache else None,
            force=args.force,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"rule-engine-fetch-assets: error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    if failures:
        print(
            f"rule-engine-fetch-assets: {len(failures)} provider(s) failed: {', '.join(failures)}",
            file=sys.stderr,
        )
        return EXIT_FAIL
    print("rule-engine-fetch-assets: done.")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
