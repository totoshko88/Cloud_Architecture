"""``scripts/release.py publish`` / ``status``: idempotent resume, no network.

Every git/gh read goes through ``release._capture`` and every mutation through
``release.Runner``; both are replaced by a small in-memory model of GitHub and
the local repo (``World``), so each resume point is exercised without a network.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO / "scripts"))

import release  # noqa: E402

VERSION = release.read_pyproject_version(_REPO)
TAG = f"v{VERSION}"
HEAD = "a" * 40
MERGE = "b" * 40
RUN_URL = "https://github.com/o/r/actions/runs/123/job/9"


def _ok(sha_state: str = "SUCCESS") -> dict[str, Any]:
    return {
        "name": "test",
        "status": "COMPLETED",
        "conclusion": sha_state,
        "detailsUrl": RUN_URL,
        "startedAt": "2026-11-30T10:00:00Z",
    }


class World:
    """In-memory git + GitHub, driven by the commands the script issues."""

    def __init__(self, branch: str = VERSION) -> None:
        self.branch = branch
        self.remote_branch: str | None = None
        self.prs: list[dict[str, Any]] = []
        self.rollup: list[dict[str, Any]] = [_ok()]
        self.rollups: list[list[dict[str, Any]]] = []  # consumed one per poll, then self.rollup
        self.tag_local: str | None = None
        self.tag_remote: str | None = None
        self.on_main = False
        self.runs: list[dict[str, Any]] = []
        self.mutations: list[list[str]] = []
        self.fail_on: str | None = None  # a mutation prefix that fails once (SystemExit)
        self.origin_has_merge = True  # is MERGE an ancestor of origin/main (FETCH_HEAD)
        self.on_view: list[Any] = []  # callbacks consumed one per `gh pr view`

    # -- state helpers -------------------------------------------------- #
    def open_pr(self, state: str = "OPEN", head: str = HEAD) -> None:
        pr: dict[str, Any] = {"number": 7, "state": state, "url": "u", "headRefOid": head}
        pr["mergeCommit"] = {"oid": MERGE} if state == "MERGED" else None
        self.prs.append(pr)

    # -- read-only seam ------------------------------------------------- #
    def capture(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        def out(text: str = "", rc: int = 0) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, rc, text, "")

        c = " ".join(cmd)
        if c == "git branch --show-current":
            return out(self.branch)
        if c == "git status --porcelain":
            return out("")
        if c == "git rev-parse HEAD":
            return out(HEAD)
        if c.startswith("git rev-parse --verify -q refs/heads/"):
            return out(HEAD)
        if c.startswith("git ls-remote --heads"):
            return out(f"{self.remote_branch}\trefs/heads/x" if self.remote_branch else "")
        if c.startswith("git rev-parse -q --verify refs/tags/"):
            return out(self.tag_local or "", 0 if self.tag_local else 1)
        if c.startswith("git ls-remote origin refs/tags/"):
            return out(f"{self.tag_remote}\trefs/tags/{TAG}^{{}}" if self.tag_remote else "")
        if c.startswith("git merge-base --is-ancestor") and c.endswith("FETCH_HEAD"):
            return out("", 0 if self.origin_has_merge else 1)
        if c.startswith("git merge-base --is-ancestor"):
            return out("", 0 if self.on_main else 1)
        if c.startswith("gh pr list"):
            return out(json.dumps(self.prs))
        if c.startswith("gh pr view"):
            if self.on_view:
                self.on_view.pop(0)()
            roll = self.rollups.pop(0) if self.rollups else self.rollup
            pr = self.prs[-1]
            view = {"headRefOid": pr["headRefOid"], "state": pr["state"]}
            view.update(mergeCommit=pr["mergeCommit"], statusCheckRollup=roll)
            return out(json.dumps(view))
        if c.startswith("gh run list"):
            return out(json.dumps(self.runs))
        if c.startswith("git show v"):
            return out("", 128)  # no older tag in the model: the frozen-section gate skips
        raise AssertionError(f"unexpected read-only command: {c}")

    # -- mutations (applied by _Callable below) ------------------------ #
    def _apply(self, cmd: list[str]) -> None:
        c = " ".join(cmd)
        if c.startswith("git push -u"):
            self.remote_branch = HEAD
        elif c.startswith("gh pr create"):
            self.open_pr()
        elif c.startswith("gh pr merge"):
            if self.prs[-1]["state"] == "MERGED":
                raise SystemExit(f"command failed (exit 1): {c}\nPull request already merged")
            self.merge_pr()
        elif c.startswith("git tag -a"):
            self.tag_local = MERGE
        elif c == f"git push origin {TAG}":
            self.tag_remote = MERGE
        elif c.startswith("git merge --ff-only"):
            self.on_main = True

    def merge_pr(self, head: str | None = None) -> None:
        """Merge the open PR (what a click in the GitHub UI does)."""
        self.prs[-1]["state"] = "MERGED"
        self.prs[-1]["mergeCommit"] = {"oid": MERGE}
        if head:
            self.prs[-1]["headRefOid"] = head

    def commands(self) -> list[str]:
        return [" ".join(m) for m in self.mutations if m[:2] != ["git", "fetch"]]


class _Callable:
    def __init__(self, world: World, dry_run: bool) -> None:
        self.world, self.dry_run = world, dry_run

    def __call__(self, cmd: list[str], *, capture: bool = False, check: bool = True):
        self.world.mutations.append(list(cmd))
        if not self.dry_run and self.world.fail_on and " ".join(cmd).startswith(self.world.fail_on):
            self.world.fail_on = None
            raise SystemExit(f"command failed (exit 1): {' '.join(cmd)}")
        if not self.dry_run:
            self.world._apply(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    w = World()
    monkeypatch.setattr(release, "_capture", w.capture)
    monkeypatch.setattr(release, "Runner", lambda dry_run, timeout=None: _Callable(w, dry_run))
    monkeypatch.setattr(release, "restage_bootstrap", lambda: None)
    monkeypatch.setattr(release, "pin_problems", lambda root=release.REPO: [])
    monkeypatch.setattr(release, "environment_problems", lambda *a, **k: [])
    monkeypatch.setattr(release.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        release,
        "cmd_preflight",
        lambda args: pytest.fail("preflight must not run here"),
    )
    return w


def publish(*flags: str) -> int:
    args = SimpleNamespace(dry_run=False, yes=True, skip_preflight=False)
    for f in flags:
        setattr(args, f, True)
    return release.cmd_publish(args)


# --------------------------------------------------------------------------- #
# resume points
# --------------------------------------------------------------------------- #


def test_fresh_release_runs_every_step_in_order(world, capsys):
    assert publish("skip_preflight") == 0
    cmds = world.commands()
    assert [c.split()[1] if c.startswith("git") else " ".join(c.split()[:3]) for c in cmds] == [
        "push",
        "gh pr create",
        "gh pr merge",
        "tag",
        "push",
        "checkout",
        "merge",
    ]
    assert world.tag_remote == MERGE and world.on_main


def test_existing_open_pr_is_reused_not_recreated(world):
    world.remote_branch = HEAD
    world.open_pr()
    assert publish() == 0  # preflight is skipped: CI is green on the current head
    cmds = world.commands()
    assert not any(c.startswith("gh pr create") for c in cmds)
    assert not any(c.startswith("git push -u") for c in cmds)
    assert "gh pr merge 7 --merge" in cmds


def test_branch_pushed_but_no_pr_creates_only_the_pr(world):
    world.remote_branch = HEAD
    publish("skip_preflight")
    cmds = world.commands()
    assert not any(c.startswith("git push -u") for c in cmds)
    assert any(c.startswith("gh pr create") for c in cmds)


def test_merged_but_untagged_resumes_at_tag(world):
    world.open_pr("MERGED")
    assert publish() == 0
    cmds = world.commands()
    assert cmds[0].startswith(f"git tag -a {TAG} {MERGE}")
    assert f"git push origin {TAG}" in cmds
    assert not any("gh pr" in c for c in cmds)


def test_tag_pushed_but_main_not_updated_resumes_at_main(world):
    world.open_pr("MERGED")
    world.tag_local = world.tag_remote = MERGE
    assert publish() == 0
    assert world.commands() == ["git checkout main", "git merge --ff-only FETCH_HEAD"]


def test_local_tag_only_pushes_the_tag(world):
    world.open_pr("MERGED")
    world.tag_local = MERGE
    publish()
    cmds = world.commands()
    assert not any(c.startswith("git tag") for c in cmds)
    assert f"git push origin {TAG}" in cmds


def test_everything_done_is_a_no_op(world, capsys):
    world.open_pr("MERGED")
    world.tag_local = world.tag_remote = MERGE
    world.on_main = True
    assert publish() == 0
    assert world.mutations == []
    assert "already released" in capsys.readouterr().out


def test_rerun_after_a_complete_publish_is_a_no_op(world):
    publish("skip_preflight")
    world.mutations.clear()
    assert publish() == 0
    assert world.mutations == []


# --------------------------------------------------------------------------- #
# checks
# --------------------------------------------------------------------------- #


def test_failed_check_blocks_with_run_url_and_rerun_command(world, capsys):
    world.remote_branch = HEAD
    world.open_pr()
    world.rollup = [_ok("FAILURE")]
    assert publish("skip_preflight") == 1
    out = capsys.readouterr().out
    assert "BLOCKING" in out and RUN_URL in out and "gh run rerun 123 --failed" in out
    assert not any(c.startswith("gh pr merge") for c in world.commands())


def test_pending_checks_are_polled_until_green(world):
    world.remote_branch = HEAD
    world.open_pr()
    pending = {**_ok(), "status": "IN_PROGRESS", "conclusion": ""}
    world.rollups = [[], [pending]]  # not registered yet, then running; then green
    assert publish("skip_preflight") == 0


def test_pr_head_that_differs_from_local_head_blocks(world, capsys):
    world.remote_branch = HEAD
    world.open_pr(head="c" * 40)
    assert publish("skip_preflight") == 1
    assert "head" in capsys.readouterr().out
    assert not any(c.startswith("gh pr merge") for c in world.commands())


def test_newest_run_per_check_name_wins():
    old_fail = {**_ok("FAILURE"), "startedAt": "2026-11-30T09:00:00Z"}
    new_pass = {**_ok("SUCCESS"), "startedAt": "2026-11-30T10:00:00Z"}
    checks = release.parse_checks([old_fail, new_pass])
    assert [(c.name, c.state) for c in checks] == [("test", "pass")]
    assert (
        release.parse_checks([new_pass, {**old_fail, "startedAt": "2026-11-30T11:00:00Z"}])[0].state
        == "fail"
    )


def test_status_context_and_skipped_conclusions():
    checks = release.parse_checks(
        [
            {"__typename": "StatusContext", "context": "ci", "state": "PENDING"},
            {"name": "opt", "status": "COMPLETED", "conclusion": "SKIPPED"},
        ]
    )
    assert {c.name: c.state for c in checks} == {"ci": "pending", "opt": "pass"}


def test_green_ci_skips_preflight_but_red_or_missing_ci_runs_it(world, monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(release, "cmd_preflight", lambda a: calls.append(a.fast) or 0)
    world.remote_branch = HEAD
    world.open_pr()
    publish()
    assert calls == []
    w2 = World()
    monkeypatch.setattr(release, "_capture", w2.capture)
    monkeypatch.setattr(release, "Runner", lambda dry_run, timeout=None: _Callable(w2, dry_run))
    publish()
    assert calls == [False]


# --------------------------------------------------------------------------- #
# blocking messages and dry run
# --------------------------------------------------------------------------- #


def test_wrong_branch_blocks_with_the_checkout_command(world, capsys):
    world.branch = "main"
    assert publish() == 1
    assert f"git checkout {VERSION}" in capsys.readouterr().out
    assert world.mutations == []


def test_tag_on_the_wrong_commit_is_never_moved(world, capsys):
    world.open_pr("MERGED")
    world.tag_remote = "d" * 40
    assert publish() == 1
    assert "never moved" in capsys.readouterr().out
    assert world.mutations == []


def test_dry_run_prints_every_step_and_changes_nothing(world, capsys):
    assert publish("dry_run") == 0
    assert [c.split()[0] for c in world.commands()] == ["git"] + ["gh"] * 2 + ["git"] * 4
    assert world.remote_branch is None and world.tag_local is None
    out = capsys.readouterr().out
    assert "[ ] push" in out and "[ ] main" in out


def test_dry_run_marks_done_steps_and_skips_their_commands(world, capsys):
    world.remote_branch = HEAD
    world.open_pr()
    publish("dry_run")
    assert "[x] push" in capsys.readouterr().out
    assert not any(c.startswith("git push -u") for c in world.commands())


# --------------------------------------------------------------------------- #
# status
# --------------------------------------------------------------------------- #


def _status(capsys) -> str:
    assert release.cmd_status(SimpleNamespace()) == 0
    return capsys.readouterr().out


def test_status_before_anything_points_at_publish(world, capsys):
    out = _status(capsys)
    assert "PR             none" in out
    assert "scripts/release.py publish" in out.splitlines()[-1]
    assert world.mutations == []


def test_status_reports_failed_check_and_rerun_command(world, capsys):
    world.open_pr()
    world.rollup = [_ok("FAILURE")]
    out = _status(capsys)
    assert "checks (head)  fail" in out and RUN_URL in out
    assert out.splitlines()[-1] == "next           gh run rerun 123 --failed"


def test_status_after_release(world, capsys):
    world.open_pr("MERGED")
    world.tag_local = world.tag_remote = MERGE
    world.on_main = True
    world.runs = [{"databaseId": 5, "status": "completed", "conclusion": "success", "url": "ru"}]
    out = _status(capsys)
    assert f"merge commit   {MERGE}" in out
    assert "completed/success" in out and "nothing: released" in out


def test_status_is_read_only_off_the_release_branch(world, capsys):
    world.branch = "somewhere"
    out = _status(capsys)
    assert f"git checkout {VERSION}" in out


# --------------------------------------------------------------------------- #
# environment
# --------------------------------------------------------------------------- #


def test_wrong_interpreter_and_stale_install_are_actionable(tmp_path, monkeypatch):
    (tmp_path / ".venv").mkdir()
    monkeypatch.setattr(release.importlib.metadata, "version", lambda name: "0.0.1")
    problems = release.environment_problems(tmp_path, prefix="/usr", expected="9.9.9")
    text = "\n".join(problems)
    assert "not the repo venv" in text and "scripts/release.py" in text
    assert "0.0.1" in text and "pip install -e ." in text


def test_matching_install_in_the_repo_venv_is_clean(tmp_path, monkeypatch):
    (tmp_path / ".venv").mkdir()
    monkeypatch.setattr(release.importlib.metadata, "version", lambda name: "9.9.9")
    monkeypatch.delitem(sys.modules, "rule_engine", raising=False)
    assert release.environment_problems(tmp_path, str(tmp_path / ".venv"), "9.9.9") == []


def test_restage_failure_names_the_manual_command(monkeypatch):
    def boom(name: str):
        raise ImportError("no setuptools")

    monkeypatch.setattr(release.importlib, "import_module", boom)
    message = release.restage_bootstrap()
    assert message and "_stage_bootstrap()" in message and "no setuptools" in message


def test_restage_rebuilds_the_bootstrap_tree():
    assert release.restage_bootstrap() is None
    assert (_REPO / "src" / "rule_engine" / "_bootstrap" / "__init__.py").is_file()


# --------------------------------------------------------------------------- #
# 1.16 fixes: tag failure after merge, notes file, status note, confirm, timeouts
# --------------------------------------------------------------------------- #


def test_tag_failure_after_merge_says_merged_and_resume_then_resumes(world, capsys):
    world.fail_on = "git tag -a"
    assert publish("skip_preflight") == 1
    out = capsys.readouterr().out
    assert "already MERGED" in out and "PR #7" in out
    assert "scripts/release.py publish --skip-preflight --yes" in out
    assert world.prs[-1]["state"] == "MERGED" and world.tag_local is None
    # Resume: merged, untagged -> only tag, push-tag and main run again.
    world.mutations.clear()
    assert publish("skip_preflight") == 0
    cmds = world.commands()
    assert cmds[0].startswith(f"git tag -a {TAG} {MERGE}")
    assert f"git push origin {TAG}" in cmds
    assert not any("gh pr" in c or c.startswith("git push -u") for c in cmds)


def test_tag_push_failure_after_merge_resumes_at_push_tag(world, capsys):
    world.fail_on = f"git push origin {TAG}"
    assert publish("skip_preflight") == 1
    assert "already MERGED" in capsys.readouterr().out
    assert world.tag_local == MERGE and world.tag_remote is None
    world.mutations.clear()
    assert publish() == 0
    assert world.commands()[0] == f"git push origin {TAG}"


def test_dry_run_writes_the_release_notes_and_prints_the_path(world, capsys):
    notes = Path(release.tempfile.gettempdir()) / f"RELEASE_NOTES_{VERSION}.md"
    notes.unlink(missing_ok=True)
    assert publish("dry_run") == 0
    assert str(notes) in capsys.readouterr().out
    assert notes.is_file() and notes.read_text(encoding="utf-8").strip()
    notes.unlink()


def test_final_ok_line_has_no_cut_placeholder(world, capsys):
    publish("dry_run")
    out = capsys.readouterr().out
    assert "<merge-commi " not in out.replace("<merge-commit>", "")
    ok = [ln for ln in out.splitlines() if ln.startswith("OK")]
    assert ok and "<merge-commit>" not in ok[0] and "unknown until merge" in ok[0]


def test_status_note_off_a_release_branch_is_accurate(world, capsys):
    world.branch = "somewhere"
    out = _status(capsys)
    assert "is not a release branch" in out and f"git checkout {VERSION}" in out
    assert "publish needs" not in out


def test_status_note_for_an_unbumped_release_branch(world, capsys, monkeypatch):
    major, minor, patch = (int(x) for x in VERSION.split("."))
    nxt = f"{major}.{minor}.{patch + 1}"
    world.branch = nxt
    out = _status(capsys)
    assert f"bump {nxt}" in out and "is not bumped yet" in out


def test_title_is_cut_at_a_word_boundary():
    long = "1.15.0: determinism hardening, geometry properties and release tooling"
    cut = release.shorten(long, 50)
    assert len(cut) <= 50 and cut.endswith("...") and not cut[:-3].endswith(" ")
    assert long.startswith(cut[:-3])
    assert release.shorten("short", 70) == "short"
    assert release.short_sha("b" * 40) == "b" * 12
    assert release.short_sha("<merge-commit>") == "<merge-commit>"


def test_confirm_reprompts_on_empty_and_names_what_it_read(capsys):
    answers = iter(["", "  ", "y"])
    assert release.confirm("?", ask=lambda p: next(answers)) is True
    assert release.confirm("?", ask=lambda p: "maybe") is False
    assert "'maybe'" in capsys.readouterr().out


def test_confirm_eof_aborts(capsys):
    def eof(prompt: str) -> str:
        raise EOFError

    assert release.confirm("?", ask=eof) is False
    assert "aborted" in capsys.readouterr().out


def test_flush_stdin_only_on_a_tty(monkeypatch):
    import termios

    calls: list[Any] = []
    monkeypatch.setattr(termios, "tcflush", lambda fd, what: calls.append((fd, what)))

    class Stream:
        def __init__(self, tty: bool) -> None:
            self.tty = tty

        def isatty(self) -> bool:
            return self.tty

        def fileno(self) -> int:
            return 9

    release.flush_stdin(Stream(False))
    assert calls == []
    release.flush_stdin(Stream(True))
    assert calls == [(9, termios.TCIFLUSH)]


def test_network_commands_get_no_prompt_env_and_a_timeout(monkeypatch):
    seen: dict[str, Any] = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(release.subprocess, "run", fake_run)
    with pytest.raises(release.Blocked) as err:
        release.Runner(False, timeout=7)(["git", "push", "-u", "origin", "1.2.3"])
    assert seen["timeout"] == 7 and seen["env"]["GIT_TERMINAL_PROMPT"] == "0"
    msg = str(err.value)
    assert "keychain" in msg and "publish --skip-preflight --yes" in msg


def test_local_commands_have_no_timeout(monkeypatch):
    seen: dict[str, Any] = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(release.subprocess, "run", fake_run)
    release.Runner(False, timeout=7)(["git", "tag", "-a", "v1", "abc"])
    assert seen["timeout"] is None and seen["env"] is None
    assert release.is_network(["gh", "pr", "list"])
    assert release.is_network(["git", "-c", "x=y", "push", "origin", "a"])
    assert not release.is_network(["git", "rev-parse", "HEAD"])


def test_timeout_from_environment(monkeypatch):
    monkeypatch.setenv("RELEASE_NETWORK_TIMEOUT", "33")
    assert release.network_timeout() == 33.0
    assert release.network_timeout(5) == 5.0
    monkeypatch.setenv("RELEASE_NETWORK_TIMEOUT", "junk")
    assert release.network_timeout() == release.DEFAULT_NETWORK_TIMEOUT


# --------------------------------------------------------------------------- #
# 1.17 fixes: a merged PR never ends quietly without a pushed tag
# --------------------------------------------------------------------------- #


def test_success_reads_the_tag_back_from_origin_and_prints_run_hint(world, capsys):
    assert publish("skip_preflight") == 0
    out = capsys.readouterr().out
    assert f"verified: origin {TAG} -> {MERGE[:12]}" in out
    assert "about 30 minutes" in out and f"--branch {TAG}" in out


def test_push_that_leaves_no_tag_on_origin_fails_loudly(world, capsys, monkeypatch):
    real = world._apply

    def lose_tag_push(cmd: list[str]) -> None:
        if " ".join(cmd) != f"git push origin {TAG}":
            real(cmd)  # the push "succeeds" (exit 0) but origin gets nothing

    monkeypatch.setattr(world, "_apply", lose_tag_push)
    assert publish("skip_preflight") == 1
    out = capsys.readouterr().out
    assert "already MERGED" in out and "scripts/release.py publish --skip-preflight --yes" in out
    assert world.prs[-1]["state"] == "MERGED" and world.tag_remote is None


def test_ctrl_c_after_merge_exits_130_with_resume_command(world, capsys, monkeypatch):
    real = world._apply

    armed = [True]

    def interrupt(cmd: list[str]) -> None:
        if armed[0] and " ".join(cmd) == f"git push origin {TAG}":
            armed[0] = False  # Ctrl-C once; the resume run is left alone
            raise KeyboardInterrupt
        real(cmd)

    monkeypatch.setattr(world, "_apply", interrupt)
    assert publish("skip_preflight") == 130
    out = capsys.readouterr().out
    assert "INTERRUPTED" in out and "scripts/release.py status" in out
    assert "scripts/release.py publish --skip-preflight --yes" in out
    assert world.prs[-1]["state"] == "MERGED" and world.tag_remote is None
    world.mutations.clear()
    assert publish("skip_preflight") == 0  # the resume finishes the job
    assert world.tag_remote == MERGE


def test_push_timeout_after_merge_is_blocking_with_resume(world, capsys, monkeypatch):
    real = world._apply

    def hang(cmd: list[str]) -> None:
        if " ".join(cmd) == f"git push origin {TAG}":
            raise release.Blocked(release._timeout_message(cmd, 120))
        real(cmd)

    monkeypatch.setattr(world, "_apply", hang)
    assert publish("skip_preflight") == 1
    out = capsys.readouterr().out
    assert "already MERGED" in out and "did not finish in 120s" in out
    assert "scripts/release.py publish --skip-preflight --yes" in out


def test_status_says_merged_tag_missing_run_publish(world, capsys):
    world.open_pr("MERGED")
    assert release.main(["status"]) == 0
    out = capsys.readouterr().out
    assert f"PR merged, tag {TAG} missing on origin: run publish to finish" in out


def test_status_after_full_release_has_no_missing_tag_warning(world, capsys):
    world.open_pr("MERGED")
    world.tag_local = world.tag_remote = MERGE
    world.on_main = True
    release.main(["status"])
    assert "missing on origin" not in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# released CHANGELOG sections are frozen after their tag
# --------------------------------------------------------------------------- #

_TAGGED = "# Changelog\n\n## [1.1.0] - 2026-01-02\n### Fixed\n- fixed a\n- fixed b\n\n## [1.0.0] - 2026-01-01\n- first\n"


def _git_show(monkeypatch, tagged: dict[str, str]):
    def cap(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        tag = cmd[2].split(":")[0]
        text = tagged.get(tag)
        return subprocess.CompletedProcess(cmd, 0 if text is not None else 128, text or "", "")

    monkeypatch.setattr(release, "_capture", cap)


def test_released_section_with_a_new_bullet_is_blocked(monkeypatch):
    _git_show(monkeypatch, {"v1.0.0": _TAGGED, "v1.1.0": _TAGGED})
    now = _TAGGED.replace("- fixed b\n", "- fixed b\n- sneaked in\n")
    problems = release.released_section_problems(now, "1.2.0")
    assert len(problems) == 1 and "[1.1.0]" in problems[0] and "sneaked in" in problems[0]
    assert "git show v1.1.0:CHANGELOG.md" in problems[0]
    # older sections than the previous release are not judged (pre-gate history)
    assert (
        release.released_section_problems(_TAGGED.replace("- first\n", "- first\n- x\n"), "1.2.0")
        == []
    )


def test_unchanged_untagged_and_released_sections_pass(monkeypatch):
    _git_show(monkeypatch, {})  # no v1.1.0 tag in this clone
    assert release.released_section_problems(_TAGGED, "1.2.0") == []
    # the section being released is lenient even when a tag of that name exists
    _git_show(monkeypatch, {"v1.1.0": "# Changelog\n", "v1.0.0": _TAGGED})
    assert release.released_section_problems(_TAGGED, "1.1.0") == []


def test_removed_bullets_are_not_flagged(monkeypatch):
    _git_show(monkeypatch, {"v1.1.0": _TAGGED})
    assert release.released_section_problems(_TAGGED.replace("- fixed b\n", ""), "1.2.0") == []


def test_publish_blocks_on_a_frozen_section_edit(world, capsys, monkeypatch):
    monkeypatch.setattr(
        release, "released_section_problems", lambda t, v: ["CHANGELOG [1.0.0] gained"]
    )
    assert publish("skip_preflight") == 1
    assert "gained" in capsys.readouterr().out and world.prs == []


# --------------------------------------------------------------------------- #
# a PR merged by hand (GitHub UI) while publish waited, or before it ran
# --------------------------------------------------------------------------- #


def _tagged(world: World) -> bool:
    return world.tag_remote == MERGE and world.tag_local == MERGE and world.on_main


def test_case_a_pr_merged_before_the_checks_step_is_tagged(world, capsys):
    """Stale state: the PR was open when read, merged during the confirm prompt."""
    world.remote_branch = HEAD
    world.open_pr()
    world.rollup = [{**_ok(), "status": "IN_PROGRESS", "conclusion": ""}]
    world.on_view = [world.merge_pr]
    assert publish("skip_preflight") == 0
    assert _tagged(world)
    assert not any(c.startswith("gh pr merge") for c in world.commands())
    assert "merged outside this script" in capsys.readouterr().out


def test_case_b_merge_during_the_checks_wait_does_not_wait_for_ci(world, capsys):
    world.remote_branch = HEAD
    world.open_pr()
    pending = [{**_ok(), "status": "IN_PROGRESS", "conclusion": ""}]
    world.rollups = [pending, pending]
    world.on_view = [lambda: None, lambda: None, world.merge_pr]
    world.rollup = pending  # CI never finishes: the merge must end the wait
    assert publish("skip_preflight") == 0
    assert _tagged(world)
    assert "PENDING" in capsys.readouterr().out  # CI status is printed, not awaited


def test_case_b_merged_pr_with_failing_ci_is_still_tagged(world):
    world.remote_branch = HEAD
    world.open_pr()
    world.rollup = [_ok("FAILURE")]
    world.on_view = [world.merge_pr]
    assert publish("skip_preflight") == 0
    assert _tagged(world)


def test_case_c_gh_pr_merge_says_already_merged_continues_to_tag(world, capsys):
    world.remote_branch = HEAD
    world.open_pr()
    orig_apply = world._apply

    def apply(cmd: list[str]) -> None:
        if " ".join(cmd).startswith("gh pr merge"):
            world.merge_pr()  # merged by hand a moment before our merge call
            raise SystemExit("command failed (exit 1): already merged")
        orig_apply(cmd)

    world._apply = apply  # type: ignore[method-assign]
    assert publish() == 0
    assert _tagged(world)
    assert "merged meanwhile" in capsys.readouterr().out


def test_case_c_merge_failure_on_an_open_pr_still_fails(world):
    world.remote_branch = HEAD
    world.open_pr()
    world.fail_on = "gh pr merge"
    with pytest.raises(SystemExit):
        publish()
    assert world.tag_remote is None


def test_case_d_rerun_after_a_hand_merge_tags_and_fast_forwards(world, capsys):
    world.remote_branch = HEAD
    world.open_pr("MERGED")
    assert publish() == 0
    assert _tagged(world)
    assert f"verified: origin {TAG}" in capsys.readouterr().out


def test_hand_merged_different_head_is_a_loud_failure_and_no_tag(world, capsys):
    world.remote_branch = HEAD
    world.open_pr("MERGED", head="c" * 40)
    assert publish() == 1
    out = capsys.readouterr().out
    assert "merged at head cccccccccccc" in out and "NOT created" in out
    assert world.tag_local is None and world.tag_remote is None
    assert not any(c.startswith("git tag") for c in world.commands())


def test_merge_detected_in_the_wait_with_a_different_head_does_not_tag(world, capsys):
    world.remote_branch = HEAD
    world.open_pr()
    world.on_view = [lambda: world.merge_pr(head="c" * 40)]
    assert publish("skip_preflight") == 1
    assert world.tag_remote is None and "NOT created" in capsys.readouterr().out


def test_merge_commit_not_on_origin_main_is_never_tagged(world, capsys):
    world.remote_branch = HEAD
    world.open_pr("MERGED")
    world.origin_has_merge = False
    assert publish() == 1
    assert world.tag_local is None and "not on origin/main" in capsys.readouterr().out


def test_status_merged_untagged_prints_resume_and_manual_tag_commands(world, capsys):
    world.remote_branch = HEAD
    world.open_pr("MERGED")
    out = _status(capsys)
    assert release.resume_command() in out
    assert f"git tag -a {TAG} {MERGE} -m 'Release {VERSION}'" in out
    assert f"git push origin {TAG}" in out and "git fetch origin main" in out
    assert "merge --ff-only FETCH_HEAD" in out
