"""Gaps a downstream project hit first (1.20.0, FB-HM-1, FB-HM-8)."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from rule_engine.diagram_layout import flow_companion_section
from rule_engine.icon_resolver import resolve_icon
from rule_engine.layout.base import ROLE_SCOPE
from rule_engine.mapping_tree import overlay_dirs
from tests.hypermark_fixtures import build_xml, cicd_spec, lint_findings

# --- FB-HM-1: flow-steps-off-canvas ---------------------------------------------------

_FRONT = """---
id: hm-01
title: hm cicd
kb_namespace: test
section: diagrams
category: architecture
status: draft
updated: 2026-12-09
owner: team
author: test
next_review_date: 2027-06-09
tags:
  - test
related_docs: []
{extra}---

# hm cicd

## Overview

text

{flow}
## Main Content

text
"""


def _lint(
    tmp_path: Path, mode: str, *, steps: int = 6, diagram_class: str | None = None
) -> list[str]:
    """Rules found on a diagram of ``steps`` steps built in ``flow_steps=mode``."""
    base = cicd_spec(minimal=True)
    lines = ("Flow", *(f"{i}. step {i} (HTTPS)" for i in range(1, steps + 1)))
    spec = replace(base, flow_steps=mode, flow_lines=lines)
    xml = build_xml(spec)
    extra = f"diagram_class: {diagram_class}\n" if diagram_class else ""
    (tmp_path / "01-hm.diagram.md").write_text(
        _FRONT.format(extra=extra, flow=flow_companion_section(lines)), encoding="utf-8"
    )
    return [str(f["rule"]) for f in lint_findings(tmp_path, xml)]


def test_a_short_flow_with_steps_only_in_the_companion_is_flagged(tmp_path: Path) -> None:
    assert "flow-steps-off-canvas" in _lint(tmp_path, "document")


def test_the_finding_is_a_warning_naming_the_step_count(tmp_path: Path) -> None:
    _lint(tmp_path, "document")
    xml = (tmp_path / "01-hm.drawio").read_text(encoding="utf-8")
    hits = [f for f in lint_findings(tmp_path, xml) if f["rule"] == "flow-steps-off-canvas"]
    assert [(h["severity"], h["reason"]) for h in hits] == [("WARNING", "flow-steps-off-canvas:6")]


@pytest.mark.parametrize("mode", ["box", "panel"])
def test_steps_drawn_on_the_canvas_are_not_flagged(tmp_path: Path, mode: str) -> None:
    assert "flow-steps-off-canvas" not in _lint(tmp_path, mode)


def test_a_long_list_in_the_companion_is_the_sanctioned_use(tmp_path: Path) -> None:
    assert "flow-steps-off-canvas" not in _lint(tmp_path, "document", steps=13)


def test_a_landscape_may_keep_its_steps_in_the_companion(tmp_path: Path) -> None:
    rules = _lint(tmp_path, "document", diagram_class="landscape")
    assert "flow-steps-off-canvas" not in rules


# --- FB-HM-8: mediaconvert and polly --------------------------------------------------

_NEW = {"mediaconvert": "#ED7100", "polly": "#01A88D"}


@pytest.mark.parametrize("role", sorted(_NEW))
def test_new_roles_resolve_to_48_px_artwork_without_icon_packs(role: str) -> None:
    resolved = resolve_icon(role, "aws")
    assert re.search(r"/48/Arch_[A-Za-z0-9-]+_48\.svg$", resolved["style_string"])
    assert resolved["brand_hex"] == _NEW[role]
    assert ROLE_SCOPE[role] == "regional"


def test_the_new_artwork_names_the_service() -> None:
    assert (
        "Arch_AWS-Elemental-MediaConvert_48.svg"
        in resolve_icon("mediaconvert", "aws")["style_string"]
    )
    assert "Arch_Amazon-Polly_48.svg" in resolve_icon("polly", "aws")["style_string"]


def test_the_asset_root_variable_does_not_move_the_mapping_overlay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``RULE_ENGINE_ASSET_ROOT`` (1.19.0) relocates icon files only. The
    workspace-local mapping overlay is still read from ``<cwd>/mappings/local``,
    so a builder that needs it must run from the workspace root."""
    elsewhere = tmp_path / "elsewhere"
    (tmp_path / "ws" / "mappings" / "local").mkdir(parents=True)
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv("RULE_ENGINE_ASSET_ROOT", str(tmp_path / "ws"))
    assert tmp_path / "ws" / "mappings" / "local" not in overlay_dirs()
    monkeypatch.chdir(tmp_path / "ws")
    assert (tmp_path / "ws" / "mappings" / "local").resolve() in [
        p.resolve() for p in overlay_dirs()
    ]
