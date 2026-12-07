"""The muted grey is #767676 (4.54:1 on white); the old lighter grey (4.06:1) is gone."""

from __future__ import annotations

from pathlib import Path

from rule_engine.contrast import TEXT_MIN_RATIO, contrast_ratio, parse_color

ROOT = Path(__file__).resolve().parent.parent
OLD_GREY = "7E7E" + "7E"  # split so this file does not contain the literal
SCANNED = (".kiro", "src", "docs", "examples", "scripts", "tests", "mappings", "README.md")
SUFFIXES = {".md", ".py", ".yaml", ".yml", ".json", ".drawio", ".toml"}


def test_new_muted_grey_passes_text_contrast_on_white():
    grey = parse_color("#767676")
    white = parse_color("#FFFFFF")
    assert grey is not None and white is not None
    assert contrast_ratio(grey, white) >= TEXT_MIN_RATIO


def test_old_muted_grey_fails_text_contrast_on_white():
    grey = parse_color("#" + OLD_GREY)
    white = parse_color("#FFFFFF")
    assert grey is not None and white is not None
    assert contrast_ratio(grey, white) < TEXT_MIN_RATIO


def test_no_source_or_doc_file_uses_the_old_muted_grey():
    offenders = []
    for name in SCANNED:
        base = ROOT / name
        files = [base] if base.is_file() else sorted(base.rglob("*")) if base.is_dir() else []
        for path in files:
            if not path.is_file() or path.suffix not in SUFFIXES:
                continue
            if "vendor" in path.parts or ".venv" in path.parts:
                continue
            if OLD_GREY.lower() in path.read_text(encoding="utf-8", errors="ignore").lower():
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []
