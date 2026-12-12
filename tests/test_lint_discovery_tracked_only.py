"""1.22.0: ``--all`` discovery lints only git-tracked files inside a git repo."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from rule_engine import cli

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

_DIAGRAM_MD = "---\nid: x\n---\n# t\n"


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True,
        capture_output=True,
    )


def _rel(root: Path, found: list[str]) -> list[str]:
    return sorted(os.path.relpath(p, root).replace(os.sep, "/") for p in found)


def test_untracked_files_are_ignored_inside_a_git_repo(tmp_path: Path) -> None:
    (tmp_path / "01-topic.diagram.md").write_text(_DIAGRAM_MD, encoding="utf-8")
    (tmp_path / "02-new.drawio").write_text("<mxfile/>", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "01-topic.diagram.md")
    # Untracked: a junk note and an unadded diagram must not be discovered.
    (tmp_path / "03-junk.diagram.md").write_text("no frontmatter\n", encoding="utf-8")
    found = _rel(tmp_path, cli.discover_artifacts(str(tmp_path)))
    assert found == ["01-topic.diagram.md"]


def test_outside_git_every_file_is_walked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "02-new.drawio").write_text("<mxfile/>", encoding="utf-8")
    if cli._git_tracked_files(str(tmp_path)) is not None:
        pytest.skip("tmp_path is inside a git work tree")
    assert _rel(tmp_path, cli.discover_artifacts(str(tmp_path))) == ["02-new.drawio"]
    assert "not a git work tree" in capsys.readouterr().err
