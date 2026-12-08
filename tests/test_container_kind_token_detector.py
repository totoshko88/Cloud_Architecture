"""The container detector accepts an explicit ``kind=`` token (1.19.0)."""

from __future__ import annotations

import pytest
import yaml

from rule_engine.constants import (
    CONTAINER_KINDS,
    PROVIDERS,
    is_boundary_container_style,
    resolve_bundled_dir,
)
from rule_engine.diagram_layout import container_style
from rule_engine.icon_resolver import resolve_container


def _declared() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for provider in PROVIDERS:
        for kind in CONTAINER_KINDS:
            try:
                resolve_container(kind, provider)
            except Exception:  # kind not declared for this provider
                continue
            out.append((provider, kind))
    return out


@pytest.mark.parametrize(("provider", "kind"), _declared())
def test_kind_token_makes_any_id_a_container(provider: str, kind: str) -> None:
    style = container_style(kind, provider, with_kind_token=True)
    assert is_boundary_container_style("topo-some-id", style)


def test_declared_kinds_cover_the_six_defective_ones() -> None:
    declared = set(_declared())
    for pair in [
        ("azure", "availability_domain"),
        ("azure", "subnet"),
        ("gcp", "availability_domain"),
        ("oci", "region"),
        ("oci", "availability_domain"),
        ("oci", "fault_domain"),
    ]:
        assert pair in declared


def test_unknown_kind_token_is_not_a_container() -> None:
    assert not is_boundary_container_style("n1", "shape=label;kind=bogus")


@pytest.mark.parametrize("provider", PROVIDERS)
def test_no_node_style_carries_a_kind_token(provider: str) -> None:
    path = resolve_bundled_dir("mappings") / f"{provider}-icons.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for name, entry in (data.get("resources") or {}).items():
        style = entry.get("style", "") if isinstance(entry, dict) else str(entry)
        assert "kind=" not in style, f"{provider}/{name}"
