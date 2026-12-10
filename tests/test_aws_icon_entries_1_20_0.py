"""Every role with an AWS meaning resolves for provider ``aws`` (FB-FDE-5, FB-FDE-6).

``opensearch`` and ``acm`` had no ``aws-icons.yaml`` entry, so ``resolve_icon`` raised
``UnresolvedTypeError`` unless the icon packs were fetched and the index bridge matched.
These tests read the mapping and roles files only, so they pass without icon packs (CI
fast jobs run without ``assets/vendor``).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from rule_engine.icon_resolver import resolve_icon
from rule_engine.layout.base import ROLE_SCOPE

REPO_ROOT = Path(__file__).resolve().parents[1]
_ROLES = yaml.safe_load((REPO_ROOT / "mappings" / "roles.yaml").read_text(encoding="utf-8"))
_ROLES = _ROLES.get("roles", _ROLES)
_AWS_ROLES = sorted(r for r in ROLE_SCOPE if isinstance(_ROLES.get(r), dict) and "aws" in _ROLES[r])
_NEW = ("opensearch", "acm", "certificate_manager", "elasticsearch_service", "neptune")


def test_the_probe_sees_roles() -> None:
    assert {"opensearch", "acm", "waf", "lb"} <= set(_AWS_ROLES)


@pytest.mark.parametrize("role", _AWS_ROLES)
def test_aws_role_resolves_without_icon_packs(role: str) -> None:
    resolved = resolve_icon(role, "aws")
    assert resolved["style_string"]
    assert re.fullmatch(r"#[0-9A-Fa-f]{6}", resolved["brand_hex"])


@pytest.mark.parametrize("role", _NEW)
def test_new_entries_use_the_48_px_artwork(role: str) -> None:
    style = resolve_icon(role, "aws")["style_string"]
    assert re.search(r"/48/Arch_[A-Za-z0-9-]+_48\.svg$", style)
