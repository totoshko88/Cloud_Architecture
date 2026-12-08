"""``summary_of`` is resolved against sibling files (WARNING); unknown classes warn."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.cli import parse_artifact
from rule_engine.linter import Artifact, lint, summary_of_resolves

ROOT = Path(__file__).resolve().parent.parent
LANDSCAPE = ROOT / "examples" / "aws" / "02-aws-ha-multiregion-landscape"

_STEM = st.from_regex(r"[a-z0-9][a-z0-9-]{0,12}", fullmatch=True)
_EXT = st.sampled_from(["", ".diagram.md", ".drawio"])


def _write(directory: Path, name: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text("x", encoding="utf-8")


def _lint_copy(tmp: Path, front: dict[str, str], sibling: str | None = None) -> dict:
    """Copy the AWS landscape into ``tmp`` with ``front`` replacing its keys."""
    text = LANDSCAPE.with_suffix(".diagram.md").read_text(encoding="utf-8")
    for key, value in front.items():
        text = re.sub(rf"^{key}:.*$", f"{key}: {value}", text, count=1, flags=re.M)
    (tmp / "a.diagram.md").write_text(text, encoding="utf-8")
    (tmp / "a.drawio").write_text(LANDSCAPE.with_suffix(".drawio").read_text(), encoding="utf-8")
    if sibling:
        _write(tmp, sibling)
    return lint(parse_artifact(str(tmp / "a.drawio")))


def _rules(result: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in result["findings"]:
        out.setdefault(f["rule"], []).append(f.get("reason", ""))
    return out


@given(
    siblings=st.lists(st.tuples(_STEM, st.sampled_from([".diagram.md", ".drawio"])), max_size=5),
    ref=_STEM,
    ext=_EXT,
)
def test_resolution_matches_the_directory_listing(siblings, ref, ext):
    with tempfile.TemporaryDirectory() as d:
        here = Path(d)
        for stem, e in siblings:
            _write(here, stem + e)
        expected = any(stem == ref for stem, _ in siblings)
        assert summary_of_resolves(str(here / "x.drawio"), ref + ext) is expected


@given(stem=_STEM, folder=_STEM)
def test_a_value_naming_another_folder_never_resolves(stem, folder):
    with tempfile.TemporaryDirectory() as d:
        here = Path(d)
        _write(here / folder, stem + ".diagram.md")
        _write(here, stem + ".diagram.md")
        diagram = str(here / "x.drawio")
        assert summary_of_resolves(diagram, stem)
        assert not summary_of_resolves(diagram, f"{folder}/{stem}")
        assert not summary_of_resolves(diagram, f"../{stem}")
        assert not summary_of_resolves(diagram, os.path.join(d, folder, stem))


def test_sibling_summary_resolves_and_passes(tmp_path):
    result = _lint_copy(tmp_path, {"summary_of": "b-summary"}, "b-summary.diagram.md")
    assert "orphan-landscape" not in _rules(result)
    assert "summary-of-unresolved" not in _rules(result)


def _severity(result: dict, rule: str) -> str:
    return next(f["severity"] for f in result["findings"] if f["rule"] == rule)


def test_dangling_summary_of_warns_with_reason(tmp_path):
    result = _lint_copy(tmp_path, {"summary_of": "nothing"})
    rules = _rules(result)
    assert rules["summary-of-unresolved"] == ["summary-of-unresolved:nothing"]
    assert _severity(result, "summary-of-unresolved") == "WARNING"
    assert "orphan-landscape" not in rules


def test_cross_folder_summary_of_warns(tmp_path):
    other = tmp_path / "other"
    _write(other, "b-summary.diagram.md")
    result = _lint_copy(tmp_path, {"summary_of": "other/b-summary"})
    assert _rules(result)["summary-of-unresolved"] == ["summary-of-unresolved:other/b-summary"]


def test_empty_summary_of_is_still_orphan_landscape(tmp_path):
    result = _lint_copy(tmp_path, {"summary_of": "''"})
    assert "orphan-landscape" in _rules(result)
    assert _severity(result, "orphan-landscape") == "ERROR"
    assert "summary-of-unresolved" not in _rules(result)


def test_unknown_diagram_class_warns(tmp_path):
    result = _lint_copy(tmp_path, {"diagram_class": "landscap"})
    assert _rules(result)["unknown-diagram-class"] == ["unknown-diagram-class:landscap"]
    sev = next(f["severity"] for f in result["findings"] if f["rule"] == "unknown-diagram-class")
    assert sev == "WARNING"


def test_known_classes_do_not_warn(tmp_path):
    result = _lint_copy(tmp_path, {"summary_of": "b"}, "b.drawio")
    assert "unknown-diagram-class" not in _rules(result)


def test_programmatic_artifact_is_not_looked_up():
    art = Artifact(
        kind="diagram", is_drawio=True, diagram_class="landscape", summary_of="01-topic-summary"
    )
    rules = _rules(lint(art))
    assert "orphan-landscape" not in rules
    assert "summary-of-unresolved" not in rules
