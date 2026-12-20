"""1.25.0: ``scope-placement`` judges ``direct_connect`` as a network role.

``profiles/service-scope.yaml`` lists ``direct_connect`` under ``network`` for
every provider, so a Direct Connect node drawn outside every drawn network
boundary is ``vpc-scoped-outside-vpc`` (ERROR on a network / landscape diagram,
WARNING otherwise). The tests use committed icon references only (no fetched
packs).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from rule_engine.layout.base import provider_role_scope
from tests.test_scope_placement_provider_1_13_0_fix import _geo, _place, _scope_findings

_INDEX = json.loads(
    (Path(__file__).resolve().parents[1] / "mappings" / "icon-index.json").read_text(encoding="utf-8")
)["roles"]["direct_connect"]
_TITLE = "{p} x — a / b | 2026-12-20 | v1"
# gcp (shared Networking category glyph) and oci (stencil ref) are table-only:
# the icon does not identify the role on its own.
_JUDGED = ["aws", "azure"]


@pytest.mark.parametrize("provider", ["aws", "azure", "gcp", "oci"])
def test_table_lists_direct_connect_as_network(provider: str) -> None:
    assert provider_role_scope("direct_connect", provider) == "network"
    assert provider_role_scope("direct_connect", "generic") is None


@pytest.mark.parametrize("provider", _JUDGED)
def test_direct_connect_inside_network_is_clean(provider: str) -> None:
    g = _geo(provider)
    refs = [_place(g, "dx", 300, 300, _INDEX[provider]["ref"])]
    assert _scope_findings(g, refs, _TITLE.format(p=provider)) == []


@pytest.mark.parametrize("provider", _JUDGED)
def test_direct_connect_outside_network_is_flagged(provider: str) -> None:
    g = _geo(provider)
    refs = [_place(g, "dx", 130, 1500, _INDEX[provider]["ref"])]  # in the region, below the vpc
    sp = _scope_findings(g, refs, _TITLE.format(p=provider))
    assert len(sp) == 1 and "vpc-scoped-outside-vpc:dx" in sp[0]["reason"], sp
    assert sp[0]["severity"] == "WARNING"  # diagram_type=flow


def test_direct_connect_outside_network_is_error_on_network_diagram() -> None:
    from rule_engine.linter import Artifact, lint

    g = _geo("aws")
    refs = [_place(g, "dx", 130, 1500, _INDEX["aws"]["ref"])]
    art = Artifact(kind="diagram", node_names=[], geometry=g, icon_refs=refs,
                   title_cell=_TITLE.format(p="aws"), diagram_type="network")
    sp = [f for f in lint(art)["findings"] if f["rule"] == "scope-placement"]
    assert len(sp) == 1 and sp[0]["severity"] == "ERROR", sp


def test_multicloud_title_is_not_judged() -> None:
    g = _geo("aws")
    refs = [_place(g, "dx", 130, 1500, _INDEX["aws"]["ref"])]
    assert _scope_findings(g, refs, _TITLE.format(p="multicloud")) == []
