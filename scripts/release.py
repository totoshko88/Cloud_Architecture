#!/usr/bin/env python3
"""Release tooling: bump the version, run the gate suite, publish, inspect.

::

    python scripts/release.py bump 1.10.2 [--dry-run] [--date YYYY-MM-DD]
    python scripts/release.py preflight [--fast] [--workers N]
    python scripts/release.py publish [--dry-run] [--yes] [--skip-preflight]
                                      [--workers N] [--network-timeout SECONDS]
    python scripts/release.py status

Release sequence (PR first, tag after the merge)::

    1. git checkout -b X.Y.Z                 # branch named exactly after the version
    2. release.py bump X.Y.Z                 # pins + CHANGELOG; fill in the section
    3. pip install -e .                      # refresh installed metadata (see below)
    4. release.py preflight                  # every CI gate + the test suite
    5. git commit                            # the release commit, on the branch
    6. release.py publish                    # push, PR, wait for CI, merge, tag, push tag
    7. (review the PR; re-run publish any time, it resumes)
    8. release.py status                     # verify: tag on origin, release.yml run

``bump``
    Rewrites every version pin listed in ``rule_engine.version_pins.PINS`` (and
    nothing else, so historical prose such as "New in 1.10.0" is untouched), then
    turns an ``## [Unreleased]`` CHANGELOG section into ``## [X.Y.Z] - <today>``
    or, when there is none, inserts a skeleton section dated today. The date is
    the local system date, never a guess. ``--dry-run`` prints the diff only.
    It also moves the ``SECURITY.md`` supported-versions row to the new
    ``X.Y.x`` (and the ``< X.Y`` row below it), the latest-minor policy that the
    ``security doc matrix`` gate checks.

``preflight``
    Runs the same gates CI runs, in one command, with the project interpreter:
    version pins and CHANGELOG dates, example freshness, lint, icon, raster,
    snapshot, edge-alignment and reconcile gates, then the full test suite
    (``--fast`` skips the tests). Stops at nothing; reports every failure.
    ``--workers N`` (or the ``RELEASE_PYTEST_WORKERS`` environment variable)
    sets the pytest-xdist worker count; the default is ``auto``. Use a small N
    on a shared machine. ``publish`` accepts the same flag.

``publish``
    For a release branch named ``X.Y.Z`` that matches ``pyproject.toml``. It is
    idempotent: it reads the real state (remote branch, PR, checks on the PR's
    CURRENT head, merge commit, local and remote tag, local main) and resumes at
    the first step not yet done, so it is safe to re-run after any failure::

        push -> pr -> checks -> merge -> tag -> push-tag -> main

    * ``pr``: an open PR for the branch is reused; one is created only when none
      exists. A PR that is already merged skips straight to tagging.
    * ``checks``: waits on the head SHA of the PR only (``statusCheckRollup``),
      so reruns of an older head are never seen. A failed check is reported with
      its run URL and ``gh run rerun <id> --failed``. Where a push-triggered and a
      pull_request-triggered run share a check name, the newest run decides.
    * ``merge``: asks for confirmation (``--yes`` skips it), then merges with a
      merge commit. The tag goes on that **merge commit on main**, never on the
      branch, and the tag push is what triggers ``release.yml``.
    * The local gate suite runs first unless CI is already green on the current
      head (it would only repeat CI), the PR is merged, or ``--skip-preflight``.
    * Before the pin checks it restages the git-ignored ``src/rule_engine/
      _bootstrap`` (a build-time copy that otherwise pins the previous version),
      and it blocks with the exact command when the interpreter is not the repo
      ``.venv`` or the editable install is stale (run ``pip install -e .`` after
      every ``bump``; otherwise ``test_package_version_matches_pyproject`` fails).
    * A tag that already exists on the wrong commit is never moved: it blocks.
    * Flags: ``--dry-run`` prints every command and runs none (and writes the
      release notes file to the temp dir, printing its path); ``--yes`` skips the
      confirmation prompt (without it, stray input typed earlier is discarded and
      an empty answer asks again); ``--skip-preflight`` skips the local gate
      suite; ``--workers N`` caps the test workers of that suite.
    * Network steps (``git push``/``fetch``, ``gh``) run with
      ``GIT_TERMINAL_PROMPT=0`` and a timeout (``--network-timeout SECONDS`` or
      ``RELEASE_NETWORK_TIMEOUT``, default 120). A timeout is reported as
      BLOCKING with the likely cause (a credential or keychain prompt) and the
      resume command ``release.py publish --skip-preflight --yes``.
    * Publish is safe to re-run at any point. If tagging fails after the merge,
      the PR stays merged and the message gives the same resume command.

    Every mutating command is printed first; ``--dry-run`` prints all of them and
    runs none. A BLOCKING message always ends with the command to run next.

``status``
    Read-only. Prints branch, version, PR number and state, check summary for the
    head, merge commit, local and origin tag, the ``release.yml`` run for the tag,
    which steps are done, and the next command to run.

If SSH push fails for lack of a loaded key, git operations retry over HTTPS
through the GitHub CLI credential helper (``gh auth git-credential``); the
``origin`` remote is never modified.
"""

from __future__ import annotations

import argparse
import difflib
import importlib
import importlib.metadata
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]

# Icon packs the CI pipelines fetch (``fetch_assets.py --only ...``). One list
# here; ``tests/test_release_tooling.py`` asserts every CI fetch line matches it.
CI_ASSET_PACKS = (
    "gcp_category",
    "gcp_core",
    "azure",
    "aws",
    "oci",
    "kubernetes",
    "opensource",
)


def _ensure_project_interpreter() -> None:
    """Re-exec under ``.venv/bin/python`` when the current one lacks the deps."""
    try:
        import yaml  # noqa: F401

        import rule_engine  # noqa: F401
    except ImportError:
        venv = REPO / ".venv" / "bin" / "python"
        # Compare prefixes, not resolved paths: a venv interpreter is a symlink
        # to the base interpreter, so the two resolve to the same file.
        in_venv = Path(sys.prefix).resolve() == (REPO / ".venv").resolve()
        if venv.is_file() and not in_venv:
            os.execv(str(venv), [str(venv), *sys.argv])
        sys.path.insert(0, str(REPO / "src"))


_ensure_project_interpreter()
sys.path.insert(0, str(REPO / "src"))

from rule_engine.version_guard import (  # noqa: E402
    changelog_date_problems,
    latest_changelog_version,
    read_pyproject_version,
)
from rule_engine.version_pins import PINS, SEMVER_RE, read_pin, rewrite_pin  # noqa: E402

CHANGELOG = REPO / "CHANGELOG.md"
SECURITY = REPO / "SECURITY.md"
#: SECURITY.md matrix rows: the supported ``| 1.15.x |`` and the ``| < 1.15 |`` row.
_SECURITY_SUPPORTED_ROW = re.compile(
    r"^(\|\s*v?)\d+\.\d+(\.(?:x|\*)\s*\|\s*(?::white_check_mark:|\u2705))", re.M
)
_SECURITY_OLDER_ROW = re.compile(r"^(\|\s*<\s*v?)\d+\.\d+(\s*\|)", re.M)
UNRELEASED_RE = re.compile(r"^## \[Unreleased\][^\n]*\n", re.MULTILINE | re.IGNORECASE)
FIRST_RELEASE_RE = re.compile(r"^## \[v?\d", re.MULTILINE)
PLACEHOLDER = "TODO: describe this release"

#: Snapshot -> diagram pairs the reconcile gate checks (mirrors ci.yml).
RECONCILE_PAIRS: tuple[tuple[str, str, str], ...] = (
    (
        "aws",
        "examples/aws/inventory-aws-123456789012-us-east-1-2026-09-22_1430",
        "examples/aws/01-aws-agent-platform.drawio",
    ),
    (
        "generic",
        "examples/generic/inventory-generic-env-prod-region-1-2026-09-22_1430",
        "examples/generic/01-generic-reference-architecture.drawio",
    ),
)


def _semver(v: str) -> tuple[int, int, int]:
    a, b, c = (int(x) for x in v.split("."))
    return a, b, c


# --------------------------------------------------------------------------- #
# bump
# --------------------------------------------------------------------------- #


def changelog_with_release(text: str, version: str, day: date) -> str:
    """Return ``text`` with a ``## [version] - day`` section at the top."""
    heading = f"## [{version}] - {day.isoformat()}\n"
    if re.search(rf"^## \[v?{re.escape(version)}\]", text, re.MULTILINE):
        raise ValueError(f"CHANGELOG already has a [{version}] section")
    if UNRELEASED_RE.search(text):
        return UNRELEASED_RE.sub(heading, text, count=1)
    match = FIRST_RELEASE_RE.search(text)
    skeleton = f"{heading}\n### Fixed\n\n- {PLACEHOLDER}\n\n"
    if match is None:
        return text.rstrip("\n") + "\n\n" + skeleton
    return text[: match.start()] + skeleton + text[match.start() :]


def security_with_minor(text: str, version: str) -> str:
    """Point the SECURITY.md supported row at ``version``'s minor (``1.16.x``).

    Only the digits change, so the column padding stays. A file without the
    matrix is returned unchanged.
    """
    minor = ".".join(version.split(".")[:2])
    text = _SECURITY_SUPPORTED_ROW.sub(lambda m: f"{m.group(1)}{minor}{m.group(2)}", text)
    return _SECURITY_OLDER_ROW.sub(lambda m: f"{m.group(1)}{minor}{m.group(2)}", text)


def cmd_bump(args: argparse.Namespace) -> int:
    new = args.version.lstrip("v")
    if not SEMVER_RE.match(new):
        print(f"error: {args.version!r} is not X.Y.Z", file=sys.stderr)
        return 2
    current = read_pyproject_version(REPO)
    if current and _semver(new) <= _semver(current) and not args.force:
        print(f"error: {new} is not newer than {current} (use --force)", file=sys.stderr)
        return 2
    day = date.fromisoformat(args.date) if args.date else date.today()

    edits: list[tuple[Path, str, str]] = []
    for pin in PINS:
        path = REPO / pin.path
        if not path.is_file():
            if pin.required:
                print(f"error: required pin file missing: {pin.path}", file=sys.stderr)
                return 1
            continue
        old, new_text = rewrite_pin(REPO, pin, new)
        edits.append((path, old, new_text))
    old_cl = CHANGELOG.read_text(encoding="utf-8")
    edits.append((CHANGELOG, old_cl, changelog_with_release(old_cl, new, day)))
    if SECURITY.is_file():
        old_sec = SECURITY.read_text(encoding="utf-8")
        edits.append((SECURITY, old_sec, security_with_minor(old_sec, new)))

    for path, old, new_text in edits:
        rel = str(path.relative_to(REPO))
        if args.dry_run:
            sys.stdout.writelines(
                difflib.unified_diff(
                    old.splitlines(True), new_text.splitlines(True), f"a/{rel}", f"b/{rel}", n=1
                )
            )
        elif old != new_text:
            path.write_text(new_text, encoding="utf-8")
            print(f"bumped {rel}")
    if not args.dry_run:
        print(
            f"OK: {current} -> {new}, CHANGELOG dated {day.isoformat()}. "
            f"Fill in the CHANGELOG section, then run preflight."
        )
    return 0


# --------------------------------------------------------------------------- #
# preflight
# --------------------------------------------------------------------------- #


def pin_problems(root: Path = REPO) -> list[str]:
    """Every present pin must hold the ``pyproject.toml`` version."""
    expected = read_pyproject_version(root)
    problems: list[str] = []
    for pin in PINS:
        found = read_pin(root, pin)
        if found is None:
            if pin.required:
                problems.append(f"{pin.path}: required pin file is missing")
            continue
        if len(found) != pin.count:
            problems.append(f"{pin.path}: expected {pin.count} pin(s), found {len(found)}")
        for value in found:
            if value != expected:
                problems.append(f"{pin.path}: pins {value}, pyproject.toml says {expected}")
    newest = latest_changelog_version((Path(root) / "CHANGELOG.md").read_text(encoding="utf-8"))
    if newest != expected:
        problems.append(f"CHANGELOG.md newest section is {newest}, pyproject.toml says {expected}")
    return problems


_BULLET_RE = re.compile(r"^\s*[-*] +(.+?)\s*$", re.MULTILINE)
_SECTION_VERSION_RE = re.compile(r"^##\s*\[v?(\d+\.\d+\.\d+)\]", re.MULTILINE)


def released_section_problems(text: str, version: str) -> list[str]:
    """The previous release's section must not gain bullets after its tag.

    Each bullet of the newest older ``## [X.Y.Z]`` section must also be in
    ``git show vX.Y.Z:CHANGELOG.md`` (the section being released is skipped: it has no tag yet).
    shortcut: only the previous release is checked, because older sections carry edits made
    before this gate existed (1.0.0 to 1.11.0 would all fail); extend the loop once they are
    reconciled. Bullets are compared by their first line, so a reworded bullet counts as added.
    """
    older = [v for v in _SECTION_VERSION_RE.findall(text) if v != version]
    if not older:
        return []
    old = older[0]
    tag = f"v{old}"
    shown = _capture(["git", "show", f"{tag}:CHANGELOG.md"])
    if shown.returncode != 0:
        return []  # no such tag in this clone (or the file did not exist yet)
    was = set(_BULLET_RE.findall(_section_body(shown.stdout, old)))
    added = [b for b in _BULLET_RE.findall(_section_body(text, old)) if b not in was]
    if not added:
        return []
    return [
        f"CHANGELOG [{old}] gained {len(added)} bullet(s) after tag {tag}, e.g. "
        f"{shorten(added[0], 60)!r}; a released section is frozen: move them under the "
        f"section being released, or revert them (git show {tag}:CHANGELOG.md)"
    ]


def _section_body(text: str, version: str) -> str:
    m = re.search(
        r"^##\s*\[v?" + re.escape(version) + r"\][^\n]*\n(.*?)(?=^##\s*\[|\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    return m.group(1) if m else ""


def resolve_workers(value: str | None = None) -> str:
    """pytest-xdist worker count: ``value``, else ``RELEASE_PYTEST_WORKERS``, else ``auto``."""
    raw = (value or os.environ.get("RELEASE_PYTEST_WORKERS") or "auto").strip()
    if raw != "auto" and not (raw.isdigit() and int(raw) > 0):
        raise SystemExit(f"error: workers must be 'auto' or a positive integer, got {raw!r}")
    return raw


def _gate_steps(fast: bool, workers: str | None = None) -> list[tuple[str, list[str]]]:
    """The local gate suite, mirroring the CI ``validate`` + ``test`` stages.

    This must stay a SUPERSET of the gate commands the CI pipelines run, so a
    green ``preflight`` means a green CI (REVIEW.md audit H3). The icon packs
    are fetched FIRST, fail-closed exactly as CI does, because the icon/raster/
    layout-split gates verify committed data-URI examples against the fetched
    pack bytes — without the fetch, ``verify-icon --strict`` passes on near-zero
    verification. ``tests/test_release_tooling.py`` asserts this set covers the
    CI gate commands so the two cannot drift.
    """
    py = sys.executable
    steps: list[tuple[str, list[str]]] = [
        # Single-source-of-truth / docs guards (CI "always-run" stage). CHANGELOG
        # dates are already checked in-process by cmd_preflight, so they are not
        # repeated here.
        ("python docs floor", [py, "-m", "rule_engine.version_guard", "--python-docs", "."]),
        ("aws asset date", [py, "-m", "rule_engine.version_guard", "--aws-asset-date", "."]),
        ("security doc matrix", [py, "-m", "rule_engine.version_guard", "--security-doc", "."]),
        # Fetch the official packs so the icon/raster/split gates verify against
        # real bytes, not an empty asset root. Fail-closed, as CI is.
        (
            "fetch icon packs",
            [
                py,
                "scripts/fetch_assets.py",
                "--only",
                *CI_ASSET_PACKS,
            ],
        ),
        ("asset paths", [py, "-m", "rule_engine.asset_paths_guard"]),
        (
            "icon index freshness",
            [
                py,
                "-m",
                "rule_engine.build_icon_sets_cli",
                "--check",
                "--no-fetch",
                "--allow-missing",
            ],
        ),
        (
            "schema",
            [
                py,
                "-m",
                "rule_engine.validate_schema_cli",
                "--schema",
                "schemas/inventory.schema.json",
                "--targets",
                "examples/**/*.json",
            ],
        ),
        ("example freshness", [py, "scripts/regen_examples.py", "--check"]),
        ("lint", [py, "-m", "rule_engine.cli", "--all", "--fail-on", "error,critical"]),
        ("icon references", [py, "-m", "rule_engine.verify_icon", "--all", "--strict"]),
        ("raster budget", [py, "-m", "rule_engine.raster_gate"]),
        (
            "snapshot shape",
            [py, "-m", "rule_engine.snapshot_gate", "--root", "examples", "--strict"],
        ),
        ("snapshot data freshness", [py, "scripts/build_example_snapshots.py", "--check"]),
    ]
    for provider, snap, diagram in RECONCILE_PAIRS:
        steps.append(
            (
                f"reconcile {provider}",
                [
                    py,
                    "-m",
                    "rule_engine.reconcile",
                    "--provider",
                    provider,
                    "--snapshot",
                    snap,
                    "--diagram",
                    diagram,
                ],
            )
        )
    drawios = sorted(str(p.relative_to(REPO)) for p in (REPO / "examples").rglob("*.drawio"))
    for d in drawios:
        steps.append((f"edge alignment {d}", [py, "scripts/orthogonalise_drawio.py", "--check", d]))
    if not fast:
        # 1.13.0: run the suite in parallel when pytest-xdist is installed;
        # the worker count is ``--workers`` / RELEASE_PYTEST_WORKERS, default auto.
        xdist = (
            ["-n", resolve_workers(workers)]
            if importlib.util.find_spec("xdist") is not None
            else []
        )
        steps.append(("test suite", [py, "-m", "pytest", "-q", *xdist]))
    return steps


def cmd_preflight(args: argparse.Namespace) -> int:
    failures: list[str] = []

    def report(name: str, problems: list[str]) -> None:
        if problems:
            failures.append(name)
            print(f"FAIL  {name}")
            for p in problems:
                print(f"        {p}")
        else:
            print(f"ok    {name}")

    report("version pins", pin_problems())
    report("changelog dates", changelog_date_problems(CHANGELOG.read_text(encoding="utf-8")))
    report(
        "released changelog sections",
        released_section_problems(
            CHANGELOG.read_text(encoding="utf-8"), read_pyproject_version(REPO)
        ),
    )
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"))
    for name, cmd in _gate_steps(args.fast, getattr(args, "workers", None)):
        result = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True)
        tail = (result.stdout + result.stderr).strip().splitlines()[-6:]
        report(name, [] if result.returncode == 0 else [f"exit {result.returncode}", *tail])
    if failures:
        print(f"\nBLOCKING: {len(failures)} gate(s) failed: {', '.join(failures)}")
        return 1
    print("\nOK: preflight passed" + (" (tests skipped: --fast)" if args.fast else ""))
    return 0


# --------------------------------------------------------------------------- #
# publish
# --------------------------------------------------------------------------- #


DEFAULT_NETWORK_TIMEOUT = 120.0


def network_timeout(value: float | None = None) -> float:
    """Seconds a network git/gh command may run: ``value``, ``RELEASE_NETWORK_TIMEOUT``, 120."""
    if value:
        return float(value)
    raw = os.environ.get("RELEASE_NETWORK_TIMEOUT", "")
    try:
        return float(raw) if raw and float(raw) > 0 else DEFAULT_NETWORK_TIMEOUT
    except ValueError:
        return DEFAULT_NETWORK_TIMEOUT


def resume_command() -> str:
    return f"{sys.executable} scripts/release.py publish --skip-preflight --yes"


def is_network(cmd: Sequence[str]) -> bool:
    """True for commands that talk to GitHub (``gh``, ``git push/fetch/ls-remote``)."""
    if not cmd:
        return False
    if cmd[0] == "gh":
        return True
    words = [c for c in cmd[1:] if not c.startswith("-") and "=" not in c]
    return cmd[0] == "git" and any(w in {"push", "fetch", "ls-remote"} for w in words[:3])


def _no_prompt_env() -> dict[str, str]:
    """Never let git or gh wait on a terminal prompt nobody is watching."""
    return dict(os.environ, GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")


def _timeout_message(cmd: Sequence[str], seconds: float) -> str:
    return (
        f"`{' '.join(cmd)}` did not finish in {seconds:g}s. The likely cause is a credential or "
        "keychain prompt waiting for input (unlock the keychain or run `gh auth status`), or no "
        "network. Fix it, then resume with: " + resume_command()
    )


class Runner:
    """Print every command; run it only when not a dry run."""

    def __init__(self, dry_run: bool, timeout: float | None = None) -> None:
        self.dry_run = dry_run
        self.timeout = network_timeout(timeout)

    def __call__(
        self, cmd: Sequence[str], *, capture: bool = False, check: bool = True
    ) -> subprocess.CompletedProcess:
        print("  $ " + " ".join(shlex.quote(c) for c in cmd))
        if self.dry_run:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        net = is_network(cmd)
        try:
            result = subprocess.run(
                cmd,
                cwd=REPO,
                text=True,
                capture_output=capture,
                env=_no_prompt_env() if net else None,
                timeout=self.timeout if net else None,
            )
        except subprocess.TimeoutExpired:
            raise Blocked(_timeout_message(cmd, self.timeout)) from None
        if check and result.returncode != 0:
            raise SystemExit(
                f"command failed (exit {result.returncode}): {' '.join(cmd)}\n"
                f"{(result.stderr or '') if capture else ''}"
            )
        return result


def _capture(cmd: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run a READ-ONLY command and capture it. The one seam tests stub (no network)."""
    net = is_network(cmd)
    try:
        return subprocess.run(
            list(cmd),
            cwd=REPO,
            text=True,
            capture_output=True,
            env=_no_prompt_env() if net else None,
            timeout=network_timeout() if net else None,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(list(cmd), 127, "", f"{cmd[0]}: command not found")
    except subprocess.TimeoutExpired:
        raise Blocked(_timeout_message(cmd, network_timeout())) from None


def _git(*args: str) -> str:
    return _capture(["git", *args]).stdout.strip()


def _https_url() -> str:
    name = subprocess.run(
        ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
        cwd=REPO,
        text=True,
        capture_output=True,
    ).stdout.strip()
    if not name:
        raise SystemExit("cannot resolve the GitHub repository (is `gh` authenticated?)")
    return f"https://github.com/{name}.git"


def _git_remote(run: Runner, *args: str) -> None:
    """``git <args> origin …``, retried over HTTPS via the gh credential helper."""
    result = run(["git", *args[:1], "origin", *args[1:]], capture=True, check=False)
    if result.returncode == 0:
        return
    err = result.stderr or ""
    if "publickey" in err or "Could not read from remote" in err:
        print("  SSH push failed; retrying over HTTPS with the gh credential helper")
        run(
            [
                "git",
                "-c",
                "credential.helper=",
                "-c",
                "credential.helper=!gh auth git-credential",
                *args[:1],
                _https_url(),
                *args[1:],
            ]
        )
        return
    raise SystemExit(f"git {' '.join(args)} failed:\n{err}")


def shorten(text: str, limit: int) -> str:
    """Cut ``text`` to ``limit`` characters at a word boundary, ending in an ellipsis."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 3].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (cut or text[: limit - 3]) + "..."


def short_sha(sha: str) -> str:
    """12 hex characters of a commit id; a placeholder such as ``<merge-commit>`` as is."""
    return sha[:12] if re.fullmatch(r"[0-9a-f]{12,40}", sha) else sha


def _theme(section: str) -> str:
    m = re.search(r"\*\*Theme:\s*(.+?)\*\*", section)
    return m.group(1).rstrip(".") if m else "release"


# --------------------------------------------------------------------------- #
# release state (read-only; shared by ``status`` and ``publish``)
# --------------------------------------------------------------------------- #

_PASS = {"SUCCESS", "NEUTRAL", "SKIPPED"}
_FAIL = {
    "FAILURE",
    "CANCELLED",
    "TIMED_OUT",
    "ACTION_REQUIRED",
    "STARTUP_FAILURE",
    "STALE",
    "ERROR",
}
_RUN_ID_RE = re.compile(r"/actions/runs/(\d+)")


class Blocked(Exception):
    """A step cannot continue; the message names the exact next command."""


@dataclass(frozen=True)
class Check:
    name: str
    state: str  # "pass" | "fail" | "pending"
    url: str = ""

    @property
    def run_id(self) -> str | None:
        m = _RUN_ID_RE.search(self.url)
        return m.group(1) if m else None


@dataclass
class ReleaseState:
    version: str
    tag: str
    branch: str
    head: str = ""
    remote_branch_sha: str | None = None
    pr: dict[str, Any] | None = None
    checks: list[Check] = field(default_factory=list)
    tag_local: str | None = None  # commit the local tag points at
    tag_remote: str | None = None  # commit the remote tag points at
    main_has_merge: bool = False
    release_run: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def merged(self) -> bool:
        return bool(self.pr and self.pr.get("state") == "MERGED")

    @property
    def merge_sha(self) -> str:
        return str(((self.pr or {}).get("mergeCommit") or {}).get("oid") or "")

    @property
    def pr_number(self) -> int | None:
        return int(self.pr["number"]) if self.pr else None

    @property
    def checks_state(self) -> str:
        """``pass`` / ``fail`` / ``pending`` / ``none`` for the PR's current head."""
        if not self.checks:
            return "none"
        states = {c.state for c in self.checks}
        return "fail" if "fail" in states else "pending" if "pending" in states else "pass"


def _json(cmd: Sequence[str]) -> Any:
    result = _capture(cmd)
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except ValueError:
        return None


def pr_for_branch(branch: str) -> dict[str, Any] | None:
    """The open PR for ``branch`` into main, else the newest merged one, else ``None``."""
    prs = _json(
        [
            "gh", "pr", "list", "--head", branch, "--base", "main", "--state", "all",
            "--limit", "20", "--json", "number,state,url,headRefOid,mergeCommit",
        ]
    )  # fmt: skip
    if not prs:
        return None
    for wanted in ("OPEN", "MERGED"):
        match = sorted((p for p in prs if p.get("state") == wanted), key=lambda p: p["number"])
        if match:
            return dict(match[-1])
    return None  # only CLOSED PRs: publish opens a fresh one


def parse_checks(rollup: Sequence[dict[str, Any]]) -> list[Check]:
    """One :class:`Check` per check name, taken from the NEWEST run of that name.

    ``statusCheckRollup`` already holds only the PR's current head commit, so
    reruns of an older head never appear. A push-triggered and a
    pull_request-triggered run share a name; the later one wins, which is the
    run a human would rerun.
    """
    newest: dict[str, tuple[str, Check]] = {}
    for item in rollup:
        name = str(item.get("name") or item.get("context") or "?")
        if item.get("__typename") == "StatusContext" or "state" in item:
            raw = str(item.get("state", "")).upper()
            done = raw not in {"PENDING", "EXPECTED", ""}
            verdict = raw
            url = str(item.get("targetUrl") or "")
        else:
            done = str(item.get("status", "")).upper() == "COMPLETED"
            verdict = str(item.get("conclusion") or "").upper()
            url = str(item.get("detailsUrl") or "")
        state = "pending" if not done else "pass" if verdict in _PASS else "fail"
        stamp = str(item.get("startedAt") or item.get("completedAt") or "")
        if name not in newest or stamp >= newest[name][0]:
            newest[name] = (stamp, Check(name, state, url))
    return [c for _, c in sorted(newest.values(), key=lambda t: t[1].name)]


def pr_view(number: int) -> dict[str, Any]:
    """The PR's head, state, merge commit and check rollup (``{}`` when unreadable)."""
    fields = "headRefOid,state,mergeCommit,statusCheckRollup"
    data = _json(["gh", "pr", "view", str(number), "--json", fields])
    return dict(data) if data else {}


def pr_checks(number: int) -> tuple[str, list[Check]]:
    """``(headRefOid, checks)`` for the PR's current head."""
    data = pr_view(number)
    return str(data.get("headRefOid", "")), parse_checks(data.get("statusCheckRollup") or [])


def _remote_tag_commit(tag: str) -> str | None:
    result = _capture(["git", "ls-remote", "origin", f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"])
    if result.returncode != 0:
        return None
    sha = ""
    for line in result.stdout.splitlines():
        value, _, ref = line.partition("\t")
        if ref.endswith("^{}"):
            return value  # annotated tag: the peeled commit
        sha = value
    return sha or None


def collect_state(version: str, branch: str) -> ReleaseState:
    """Read every fact the release steps depend on. Never mutates anything."""
    tag = f"v{version}"
    st = ReleaseState(version=version, tag=tag, branch=branch, head=_git("rev-parse", "HEAD"))
    ls = _capture(["git", "ls-remote", "--heads", "origin", f"refs/heads/{branch}"])
    if ls.returncode == 0 and ls.stdout.strip():
        st.remote_branch_sha = ls.stdout.split()[0]
    st.pr = pr_for_branch(branch)
    if st.pr:
        head_oid, st.checks = pr_checks(int(st.pr["number"]))
        if head_oid and st.head and head_oid != st.head and not st.merged:
            st.notes.append(f"PR head {head_oid[:12]} differs from local HEAD {st.head[:12]}")
    local = _capture(["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}"])
    st.tag_local = local.stdout.strip() or None if local.returncode == 0 else None
    st.tag_remote = _remote_tag_commit(tag)
    if st.merge_sha:
        anc = _capture(["git", "merge-base", "--is-ancestor", st.merge_sha, "refs/heads/main"])
        st.main_has_merge = anc.returncode == 0
    runs = _json(
        [
            "gh", "run", "list", "--workflow", "release.yml", "--branch", tag, "--limit", "1",
            "--json", "databaseId,status,conclusion,url",
        ]
    )  # fmt: skip
    st.release_run = runs[0] if runs else None
    return st


#: Resume points, in order. ``publish`` runs the first step that is not done.
STEPS = ("push", "pr", "checks", "merge", "tag", "push-tag", "main")


def steps_done(st: ReleaseState) -> dict[str, bool]:
    pushed = st.remote_branch_sha == st.head and bool(st.head)
    merged = st.merged
    return {
        "push": pushed or merged,
        "pr": st.pr is not None,
        "checks": merged or (st.pr is not None and st.checks_state == "pass" and not st.notes),
        "merge": merged,
        "tag": bool(st.merge_sha) and st.tag_local == st.merge_sha,
        "push-tag": bool(st.merge_sha) and st.tag_remote == st.merge_sha,
        "main": st.main_has_merge,
    }


def state_conflicts(st: ReleaseState) -> list[str]:
    """Facts that make resuming unsafe (a tag on the wrong commit, a moved PR head)."""
    out: list[str] = []
    if st.merge_sha:
        if st.tag_local and st.tag_local != st.merge_sha:
            out.append(
                f"local tag {st.tag} points at {st.tag_local[:12]}, not the merge commit "
                f"{st.merge_sha[:12]}; fix it with: git tag -d {st.tag}   (then re-run publish)"
            )
        if st.tag_remote and st.tag_remote != st.merge_sha:
            out.append(
                f"origin tag {st.tag} points at {st.tag_remote[:12]}, not the merge commit "
                f"{st.merge_sha[:12]}; a pushed tag is never moved by this script: resolve by hand"
            )
    elif st.tag_remote:
        out.append(f"origin already has tag {st.tag} but no merged PR was found for {st.branch}")
    return out


def next_command(st: ReleaseState, python: str = "python") -> str:
    """The single command a human should run next."""
    done = steps_done(st)
    if all(done.values()):
        return "nothing: released" + (
            "" if st.release_run else "; release.yml has not started (check the Actions tab)"
        )
    if st.checks_state == "fail" and not st.merged:
        for c in st.checks:
            if c.state == "fail" and c.run_id:
                return f"gh run rerun {c.run_id} --failed"
        return f"gh pr checks {st.pr_number}"
    return f"{python} scripts/release.py publish"


def _merged_untagged_lines(st: ReleaseState) -> list[str]:
    """Resume command and the manual tag commands for a merged PR with no tag on origin."""
    sha = st.merge_sha or "<merge-commit>"
    lines = [
        f"WARNING        PR merged, tag {st.tag} missing on origin: run publish to finish "
        "(a merge on GitHub does not tag):",
        f"    resume     {resume_command()}",
        "    or by hand:",
    ]
    if not st.merge_sha:
        lines.append(f"      gh pr view {st.pr_number} --json mergeCommit   # get the SHA")
    lines += [
        "      git fetch origin main",
        f"      git tag -a {st.tag} {sha} -m 'Release {st.version}'",
        f"      git push origin {st.tag}",
        "      git checkout main && git merge --ff-only FETCH_HEAD",
    ]
    return lines


def render_status(st: ReleaseState, python: str = "python") -> str:
    done = steps_done(st)
    lines = [f"version        {st.version}", f"branch         {st.branch}"]
    pr = st.pr
    lines.append(
        f"PR             #{pr['number']} {pr['state']} {pr.get('url', '')}"
        if pr
        else "PR             none"
    )
    summary = {s: sum(1 for c in st.checks if c.state == s) for s in ("pass", "fail", "pending")}
    lines.append(
        f"checks (head)  {st.checks_state}"
        + (
            f" ({summary['pass']} pass, {summary['fail']} fail, {summary['pending']} pending)"
            if st.checks
            else ""
        )
    )
    for c in st.checks:
        if c.state != "pass":
            lines.append(f"    {c.state.upper():7} {c.name} {c.url}".rstrip())
    lines.append(f"merge commit   {st.merge_sha or 'none'}")
    lines.append(f"tag local      {st.tag_local or 'none'}")
    lines.append(f"tag origin     {st.tag_remote or 'none'}")
    run = st.release_run
    lines.append(
        f"release.yml    {run.get('status')}/{run.get('conclusion') or '-'} {run.get('url', '')}"
        if run
        else "release.yml    no run for this tag"
    )
    lines += [f"note           {n}" for n in st.notes]
    if st.merged and not (st.merge_sha and st.tag_remote == st.merge_sha):
        lines += _merged_untagged_lines(st)
    lines.append(
        "steps          " + "  ".join(f"{s}:{'done' if done[s] else 'todo'}" for s in STEPS)
    )
    lines.append(f"next           {next_command(st, python)}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# environment checks
# --------------------------------------------------------------------------- #


def restage_bootstrap() -> str | None:
    """Rebuild the git-ignored ``src/rule_engine/_bootstrap`` payload.

    It is staged at install time, so after a ``bump`` it still pins the old
    version and ``pin_problems`` would block. Returns an error string (with the
    exact manual command) when it cannot be rebuilt.
    """
    try:
        sys.path.insert(0, str(REPO))
        importlib.import_module("build_backend")._stage_bootstrap()
    except Exception as exc:  # noqa: BLE001 - any failure becomes an actionable message
        return (
            f"could not restage src/rule_engine/_bootstrap ({exc}); run: "
            f'{sys.executable} -c "import build_backend; build_backend._stage_bootstrap()"'
        )
    finally:
        if sys.path and sys.path[0] == str(REPO):
            sys.path.pop(0)
    return None


def environment_problems(
    root: Path = REPO, prefix: str | None = None, expected: str | None = None
) -> list[str]:
    """Wrong interpreter or stale editable install, each with the fix command."""
    root = Path(root)
    prefix = prefix or sys.prefix
    expected = expected or read_pyproject_version(root)
    venv = root / ".venv"
    py = venv / "bin" / "python" if venv.is_dir() else Path(sys.executable)
    problems: list[str] = []
    if venv.is_dir() and Path(prefix).resolve() != venv.resolve():
        problems.append(
            f"running under {prefix}, not the repo venv; use: {py} scripts/release.py ..."
        )
    try:
        installed: str | None = importlib.metadata.version("rule-engine")
    except importlib.metadata.PackageNotFoundError:
        installed = None
    if installed != expected:
        problems.append(
            f"installed rule-engine metadata is {installed}, pyproject.toml says {expected} "
            f"(stale editable install); run: {py} -m pip install -e ."
        )
    mod = sys.modules.get("rule_engine")
    origin = Path(getattr(mod, "__file__", "") or "").resolve()
    if mod is not None and (root / "src").resolve() not in origin.parents:
        problems.append(
            f"rule_engine is imported from {origin.parent}, not this checkout; "
            f"run: {py} -m pip install -e ."
        )
    return problems


def adopt_merged(st: ReleaseState, data: dict[str, Any], checks: list[Check]) -> None:
    """Record a PR merged outside this script; its CI is printed, never waited on."""
    assert st.pr is not None
    st.pr = {**st.pr, **{k: data[k] for k in ("state", "mergeCommit", "headRefOid") if k in data}}
    st.checks = checks
    print(f"  PR #{st.pr['number']} was merged outside this script; checks are informational now:")
    for c in checks:
        print(f"    {c.state.upper():7} {c.name} {c.url}".rstrip())


def wait_for_checks(
    st: ReleaseState,
    attempts: int = 60,
    delay: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Wait for the checks of the PR's CURRENT head; raise :class:`Blocked` on a failure.

    Polls ``gh pr view --json statusCheckRollup`` (head-scoped, so a rerun of an
    older head is never seen) instead of ``gh pr checks --watch``, which reports
    duplicate names from push and pull_request runs. Fails fast on the first
    failed check, naming it with its run URL and the rerun command.
    """
    assert st.pr is not None
    number = int(st.pr["number"])
    print(f"  waiting for checks on PR #{number} (a merge by hand is fine: publish then tags it)")
    for _ in range(attempts):
        data = pr_view(number)
        head = str(data.get("headRefOid", ""))
        checks = parse_checks(data.get("statusCheckRollup") or [])
        if data.get("state") == "MERGED":
            adopt_merged(st, data, checks)
            return
        if head and st.head and head != st.head:
            raise Blocked(
                f"PR #{number} head is {head[:12]} but local HEAD is {st.head[:12]}; "
                f"push (git push origin {st.branch}) or pull, then re-run publish"
            )
        failed = [c for c in checks if c.state == "fail"]
        if failed:
            lines = [f"checks failed on {head[:12]} (PR #{number}):"]
            for c in failed:
                lines.append(f"    - {c.name}: {c.url}")
                if c.run_id:
                    lines.append(f"      rerun: gh run rerun {c.run_id} --failed")
            lines.append("then re-run: publish (it resumes at the checks step)")
            raise Blocked("\n".join(lines))
        if checks and all(c.state == "pass" for c in checks):
            st.checks = checks
            return
        sleep(delay)
    raise Blocked(f"checks on PR #{number} did not finish; re-run publish to keep waiting")


# --------------------------------------------------------------------------- #
# publish
# --------------------------------------------------------------------------- #


def _branch_hint(version: str, branch: str) -> str:
    """Why ``branch`` is not the release branch for ``version``, and the command to fix it."""
    if SEMVER_RE.match(branch) and _semver(branch) > _semver(version):
        return (
            f"branch {branch!r} is not bumped yet (pyproject.toml says {version}); "
            f"run: python scripts/release.py bump {branch}"
        )
    local = _capture(["git", "rev-parse", "--verify", "-q", f"refs/heads/{version}"])
    existing = f"to publish {version}: git checkout {version}; " if local.returncode == 0 else ""
    return (
        f"this branch ({branch!r}) is not a release branch (one named exactly after the "
        f"pyproject.toml version, {version}); {existing}to start a release: "
        "git checkout -b X.Y.Z, then python scripts/release.py bump X.Y.Z"
    )


def cmd_status(args: argparse.Namespace) -> int:
    version = read_pyproject_version(REPO)
    if not version:
        print("BLOCKING: cannot read the version from pyproject.toml", file=sys.stderr)
        return 1
    branch = _git("branch", "--show-current")
    try:
        st = collect_state(version, version)
    except Blocked as exc:
        print(f"BLOCKING: {exc}")
        return 1
    print(render_status(st, str(Path(sys.executable))))
    if branch != version:
        print(f"note           {_branch_hint(version, branch)}")
    return 0


def flush_stdin(stream: Any = None) -> None:
    """Drop input typed while a long step ran (a no-op unless stdin is a tty)."""
    stream = stream or sys.stdin
    try:
        import termios

        if stream.isatty():
            termios.tcflush(stream.fileno(), termios.TCIFLUSH)
    except (ImportError, OSError, ValueError, AttributeError):
        pass


def confirm(prompt: str, ask: Callable[[str], str] = input) -> bool:
    """Ask y/N. An empty answer asks again; anything else but y/yes aborts, showing it."""
    flush_stdin()
    while True:
        try:
            answer = ask(prompt)
        except EOFError:
            print("aborted: no input (use --yes to skip the prompt)")
            return False
        text = answer.strip().lower()
        if not text:
            continue
        if text in {"y", "yes"}:
            return True
        print(f"aborted: read {answer!r}, expected y or yes")
        return False


def cmd_publish(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(REPO / "scripts"))
    from changelog_section import extract_section

    version = read_pyproject_version(REPO)
    branch = _git("branch", "--show-current")
    tag = f"v{version}"
    problems: list[str] = []
    if branch != version:
        problems.append(_branch_hint(version, branch))
    if _git("status", "--porcelain"):
        problems.append("working tree is not clean; commit the release first")
    section = extract_section(CHANGELOG.read_text(encoding="utf-8"), version) or ""
    if not section:
        problems.append(f"CHANGELOG.md has no [{version}] section")
    if PLACEHOLDER in section:
        problems.append("CHANGELOG section still contains the bump placeholder")
    restage_error = restage_bootstrap()
    if restage_error:
        problems.append(restage_error)
    problems += pin_problems()
    problems += changelog_date_problems(CHANGELOG.read_text(encoding="utf-8"))
    problems += released_section_problems(CHANGELOG.read_text(encoding="utf-8"), version)
    problems += environment_problems()
    try:
        st = collect_state(version, version)
    except Blocked as exc:
        print(f"BLOCKING: {exc}")
        return 1
    problems += state_conflicts(st)
    if problems:
        print("BLOCKING: cannot publish:")
        for p in problems:
            print(f"    - {p}")
        return 1

    done = steps_done(st)
    title = shorten(f"{version}: {_theme(section)}", 70)
    print(f"\nPublishing {tag} from branch {branch}: {title}")
    for note in st.notes:
        print(f"  note: {note}")
    print("Steps (resumes at the first one not done):")
    for s in STEPS:
        print(f"    [{'x' if done[s] else ' '}] {s}")
    if all(done.values()):
        print(f"\nOK: {tag} is already released ({short_sha(st.merge_sha)}).")
        return 0

    ci_green = done["pr"] and done["checks"] and not st.merged
    if not (args.skip_preflight or args.dry_run or done["merge"]):
        if ci_green:
            print("preflight skipped: CI is already green on the PR's current head")
        elif cmd_preflight(argparse.Namespace(fast=False, workers=getattr(args, "workers", None))):
            return 1

    if not args.yes and not args.dry_run:
        if not confirm("Proceed? This merges into main and triggers the release. [y/N] "):
            return 1

    run = Runner(args.dry_run, getattr(args, "network_timeout", None))
    # Not under .git/: in a git worktree ``.git`` is a file, not a directory.
    notes = Path(tempfile.gettempdir()) / f"RELEASE_NOTES_{version}.md"
    notes.write_text(section + "\n", encoding="utf-8")  # also on --dry-run, to review it
    print(f"release notes (PR body): {notes}")
    try:
        merge_sha = _run_steps(run, st, done, title, section, notes, args.dry_run)
    except Blocked as exc:
        print(f"BLOCKING: {exc}")
        return 1
    except KeyboardInterrupt:
        print(
            f"\nINTERRUPTED: publish stopped part-way. The PR may already be merged and {tag} "
            f"may not be pushed. Check: {sys.executable} scripts/release.py status\n"
            f"Resume (safe to re-run): {resume_command()}"
        )
        return 130
    if not args.dry_run:
        notes.unlink(missing_ok=True)
    shown = short_sha(merge_sha)
    if args.dry_run:
        where = (
            "the PR's merge commit (unknown until merge)"
            if merge_sha == "<merge-commit>"
            else shown
        )
        print(f"\nOK (dry run): would tag {tag} on {where}; nothing was changed.")
        return 0
    print(f"\nOK: {tag} tagged on {shown} and verified on origin (git ls-remote).")
    print(
        "release.yml now re-runs the full CI (about 30 minutes) and only then publishes the "
        f"GitHub Release.\nWatch: gh run list --workflow release.yml --branch {tag}"
    )
    return 0


def _merge_step(run: Runner, st: ReleaseState, target: int | str, dry: bool) -> None:
    """Merge the PR, unless someone already did (GitHub UI); then wait for its merge commit."""
    if not dry:
        st.pr = pr_for_branch(st.branch) or st.pr  # a hand merge since the state was read
    if not st.merged:
        try:
            run(["gh", "pr", "merge", str(target), "--merge"])
        except SystemExit:
            st.pr = pr_for_branch(st.branch) or st.pr
            if not st.merged:
                raise
            print("  `gh pr merge` failed because the PR was merged meanwhile; continuing")
    if dry:
        return
    for _ in range(6):
        st.pr = pr_for_branch(st.branch)
        if st.merge_sha:
            break
        time.sleep(5)


def _check_merged_head(st: ReleaseState) -> None:
    """Stop loudly when the merged head is not the release branch head: never tag it."""
    merged_head = str((st.pr or {}).get("headRefOid") or "")
    if merged_head and st.head and merged_head != st.head:
        raise Blocked(
            f"PR #{st.pr_number} was merged at head {merged_head[:12]} but this branch is at "
            f"{st.head[:12]}; {st.tag} was NOT created. Check which commit should be released "
            f"(git log, gh pr view {st.pr_number}); tag by hand if the merged one is right: "
            f"git tag -a {st.tag} {st.merge_sha or '<merge-commit>'} -m 'Release {st.version}'"
        )


def _run_steps(
    run: Runner,
    st: ReleaseState,
    done: dict[str, bool],
    title: str,
    section: str,
    notes: Path,
    dry: bool,
) -> str:
    branch, tag = st.branch, st.tag

    def skip(step: str) -> bool:
        if done[step]:
            print(f"  (skip {step}: already done)")
        return done[step]

    if not skip("push"):
        _git_remote(run, "push", "-u", branch)
    number = st.pr_number
    if not skip("pr"):
        created = run(
            [
                "gh", "pr", "create", "--base", "main", "--head", branch,
                "--title", title, "--body-file", str(notes),
            ]
        )  # fmt: skip
        if not dry:
            st.pr = pr_for_branch(branch)
            if st.pr is None:
                raise Blocked(f"PR was not found after creation: {created.stderr}")
            number = st.pr_number
    if not skip("checks"):
        if dry:
            print(f"  (poll PR #{number or '<n>'} checks for the current head until green)")
        else:
            wait_for_checks(st)
    if not skip("merge"):
        _merge_step(run, st, number or branch, dry)
    if st.merged and not dry:
        _check_merged_head(st)
    merge_sha = "<merge-commit>" if dry and not st.merge_sha else st.merge_sha
    if not merge_sha:
        raise Blocked(
            f"PR #{number or '?'} is merged or merging but no merge commit was reported yet; wait "
            f"a minute and resume with: {resume_command()}\n(by hand: gh pr view {number} "
            f"--json mergeCommit, then: git tag -a {tag} <sha> -m {shlex.quote(title)})"
        )
    try:
        if not (done["tag"] and done["main"]):
            _git_remote(run, "fetch", "main")
        on_origin = _capture(["git", "merge-base", "--is-ancestor", merge_sha, "FETCH_HEAD"])
        if not (dry or done["tag"]) and on_origin.returncode != 0:
            raise Blocked(
                f"merge commit {short_sha(merge_sha)} is not on origin/main; refusing to tag "
                f"{tag}. Check: gh pr view {number} --json mergeCommit"
            )
        if not skip("tag"):
            run(["git", "tag", "-a", tag, merge_sha, "-m", title])
        if not skip("push-tag"):
            _git_remote(run, "push", tag)
        if not skip("main"):
            run(["git", "checkout", "main"])
            run(["git", "merge", "--ff-only", "FETCH_HEAD"])
        if not dry:
            remote = _remote_tag_commit(tag)
            if remote != merge_sha:
                raise Blocked(
                    f"origin has {tag} at {short_sha(remote or 'nothing')} after the push, "
                    f"expected {short_sha(merge_sha)}"
                )
            print(f"  verified: origin {tag} -> {short_sha(remote)}")
    except (SystemExit, Blocked) as exc:
        raise Blocked(
            f"PR #{number or '?'} is already MERGED ({short_sha(merge_sha)}); tagging {tag} did not "
            f"complete: {str(exc).strip()}\nResume (publish is safe to re-run): {resume_command()}"
        ) from None
    return merge_sha


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="release", description="Rule Engine release tooling.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bump", help="rewrite every version pin and date the CHANGELOG")
    b.add_argument("version")
    b.add_argument("--date", help="release date YYYY-MM-DD (default: today)")
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--force", action="store_true", help="allow a non-increasing version")
    p = sub.add_parser("preflight", help="run the CI gate suite locally")
    p.add_argument("--fast", action="store_true", help="skip the pytest suite")
    p.add_argument("--workers", metavar="N", help="pytest-xdist workers (default: auto)")
    u = sub.add_parser("publish", help="push, PR, wait, merge, then tag the merge commit")
    u.add_argument("--dry-run", action="store_true")
    u.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    u.add_argument("--skip-preflight", action="store_true")
    u.add_argument("--workers", metavar="N", help="pytest-xdist workers for preflight")
    u.add_argument(
        "--network-timeout", type=float, metavar="SECONDS", help="timeout for git push/gh steps"
    )
    sub.add_parser("status", help="read-only: where the release stands and the next command")
    args = ap.parse_args(argv)
    handlers = {
        "bump": cmd_bump,
        "preflight": cmd_preflight,
        "publish": cmd_publish,
        "status": cmd_status,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
