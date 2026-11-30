#!/usr/bin/env python3
"""Shared builder for the HA multi-region golden **pair** (v1.3.0).

Every provider (AWS, Azure, GCP, OCI) ships the *same* highly available,
active-passive multi-region reference workload as a cross-linked pair:

- a **`flow`** summary (<= 12 nodes) — ``NN-<prov>-ha-multiregion-summary.drawio``
- a **`landscape`** as-built (~34 nodes) — ``NN-<prov>-ha-multiregion-landscape.drawio``

The *numeric layout* of both diagrams is no longer hand-authored here. It is
computed by the declarative lane-grid layout engine
(:mod:`rule_engine.layout_engine`) from the two coordinate-free
:class:`~rule_engine.layout_engine.DiagramSpec` declarations in
:mod:`rule_engine.ha_multiregion_spec`. ``layout(spec)`` places every node on the
grid, sizes the nested containers with >= one grid step of padding, selects
contact points, and routes every edge in its own corridor — the geometry a
generator used to encode by hand. This module maps that placed geometry onto the
provider skin (icons + labels + container styles) and calls
:func:`rule_engine.diagram_layout.build_diagram`.

Per-provider generators supply only a :class:`ProviderSkin` — an *icon renderer
per neutral role* (how to draw one node's glyph), the three container styles, and
the provider's region/account labels. The geometry never forks: all four
providers share byte-identical node boxes, container boxes, and edge waypoints
(only icons/labels differ). This is verified by ``tests/test_ha_generator_parity.py``.

The class contract (see ``.kiro/steering/diagram-standards.md`` -> Diagram Class)
is carried in the companion ``.diagram.md`` frontmatter, not here: the summary
declares ``diagram_class: flow`` + ``detailed_view``, the landscape declares
``diagram_class: landscape`` + ``summary_of``.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

# Make the package importable when run as a plain script (mirrors the other
# build_*_example.py scripts).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import json  # noqa: E402

from rule_engine.constants import load_terminology  # noqa: E402
from rule_engine.diagram_layout import (  # noqa: E402
    CONTAINER_PAD,
    STANDARD_LEGEND_LINES,
    Boundary,
    Edge,
    Node,
    OciStencilIcon,
    build_diagram,
    builtin_icon,
    caption_safe_plan,
    image_icon,
)
from rule_engine.ha_multiregion_spec import (  # noqa: E402
    LANDSCAPE_LEGEND_EXTRA,
    LANDSCAPE_SPEC,
    SUMMARY_SPEC,
)
from rule_engine.icon_resolver import resolve_container  # noqa: E402
from rule_engine.layout_engine import PlacedDiagram, layout  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
ICON_INDEX = REPO_ROOT / "mappings" / "icon-index.json"


def _load_icon_index() -> dict:
    """Load the committed icon index (role → resolved icon per provider)."""
    return json.loads(ICON_INDEX.read_text(encoding="utf-8"))


def index_renderer(role: str, provider: str, brand_hex: str = "#000000"):
    """Return an icon renderer for ``role``/``provider`` from the committed index.

    Image providers (aws/azure/gcp) render the resolved official pack file via a
    file-path ``image`` shape (inlined at raster export). OCI embeds the resolved
    stencil by slug. This is how generators resolve a role→icon through the index
    instead of hand-written paths (see the icon-set standardisation rules)."""
    idx = _load_icon_index()
    entry = idx["roles"].get(role, {}).get(provider)
    if not entry or entry.get("source") == "unresolved" or not entry.get("ref"):
        raise KeyError(f"icon-index has no resolved icon for role={role!r} provider={provider!r}")
    ref = entry["ref"]
    if provider == "oci":
        slug = ref.split("#", 1)[1] if "#" in ref else ref
        stencils = json.loads(
            (REPO_ROOT / "assets" / "vendor" / "oci-stencils" / "stencils.json").read_text(
                encoding="utf-8"
            )
        )
        return OciStencilIcon(stencils, slug, brand_hex)
    return image_icon(ref)


# --------------------------------------------------------------------------- #
# Node display labels (provider-neutral role names; concrete service names live
# in the companion prose). Keyed by the node id declared in the two DiagramSpecs.
# --------------------------------------------------------------------------- #
LABELS: dict[str, str] = {
    "dns": "global-dns-failover",
    "cdn": "edge-cdn",
    "wafedge": "edge-waf-policy",
    "audit": "audit-log-bucket",
    "lb_a": "lb-primary",
    "app_a": "app-primary",
    "db_a": "db-primary",
    "obj_a": "objstore-primary",
    "lb_b": "lb-passive",
    "app_b": "app-passive",
    "db_b": "db-passive",
    "obj_b": "objstore-passive",
    "queue_a": "queue-primary",
    "fn_a": "worker-primary",
    "sec_a": "secrets-primary",
    "app_a1": "app-az1",
    "cache_a1": "cache-az1",
    "db_a1": "db-writer-az1",
    "obj_a1": "objstore-az1",
    "api_a1": "api-az1",
    "app_a2": "app-az2",
    "cache_a2": "cache-az2",
    "db_a2": "db-standby-az2",
    "obj_a2": "objstore-az2",
    "api_a2": "api-az2",
    "mon_a": "observability-primary",
    # 1.13.0: a passive-region peer marked ``standby`` already reads
    # ``<name>-standby`` (the overlay label channel), so its base name drops the
    # redundant ``-passive`` (``secrets-passive-standby`` ran past the region
    # box: container-padding ``caption-outside-container``).
    "queue_b": "queue",
    "fn_b": "worker",
    "sec_b": "secrets",
    "app_b1": "app-az1",
    "cache_b1": "cache-az1",
    "db_b1": "db-writer-az1",
    "obj_b1": "objstore-az1",
    "api_b1": "api-az1",
    "app_b2": "app-az2",
    "cache_b2": "cache-az2",
    "db_b2": "db-az2",
    "obj_b2": "objstore-az2",
    "api_b2": "api-az2",
    "mon_b": "observability",
}


def mapping_container_styles(provider: str) -> dict[str, str]:
    """Container styles for every HA container kind, read from the mapping.

    ``account`` → ``boundary``, ``region`` → ``region``, ``vpc`` →
    ``network_boundary``, ``az`` → ``availability_domain`` (the zone level).
    ``mappings/<provider>-icons.yaml`` is the single source; no builder
    hardcodes a container style (REVIEW.md D17/D18)."""
    kinds = {
        "account": "boundary",
        "region": "region",
        "vpc": "network_boundary",
        "az": "availability_domain",
    }
    return {k: resolve_container(v, provider)["style_string"] for k, v in kinds.items()}


def native_terms(provider: str) -> tuple[str, str]:
    """Return the provider's native ``(network, zone)`` caption slugs.

    Read from ``profiles/terminology.yaml`` (the terminology single source of
    truth), so a container is captioned in the provider's own words —
    ``vnet-primary`` on Azure, ``vcn-primary`` / ``ad-a1`` on OCI — rather than
    the AWS ``vpc`` / ``az`` for everyone (provider-profiles → labels are native
    names)."""
    data = load_terminology()
    net = data["resources"]["network_boundary"][provider]["label"]
    zone = (data.get("zone_label") or {}).get(provider, "AZ")
    return net.lower(), zone.lower()


def _skinned_flow(lines: Sequence[str], provider: str) -> list[str]:
    """Flow text in the provider's zone term (``AD-1`` on OCI, ``Zone-1`` on GCP)."""
    zone = (load_terminology().get("zone_label") or {}).get(provider, "AZ")
    if zone == "AZ":
        return list(lines)
    return [ln.replace("AZ-", f"{zone}-") for ln in lines]


# A provider skin: role -> icon renderer, plus the three container styles and
# region/account labels.
IconRenderer = Callable[[Node, str], str]


class ProviderSkin:
    def __init__(
        self,
        provider: str,
        renderers: dict[str, IconRenderer],
        container_styles: dict[str, str],
        account_label: str,
        region_primary: str,
        region_passive: str,
    ) -> None:
        self.provider = provider
        self.renderers = renderers
        self.container_styles = container_styles
        self.account_label = account_label
        self.region_primary = region_primary
        self.region_passive = region_passive


# --------------------------------------------------------------------------- #
# Placed-geometry → build_diagram mapping.
#
# ``layout(spec)`` returns a ``PlacedDiagram`` whose ``.nodes`` / ``.containers``
# / ``.edges`` carry the engine's computed geometry. The helpers below map that
# geometry onto the provider skin — the *same* mapping the engine's own oracle
# adapter (``layout_engine._serialize_candidate``) uses for stub icons, but with
# the REAL renderers, labels, and container styles.
# --------------------------------------------------------------------------- #

# Page margin past the rightmost/bottommost placed geometry (and past the
# right-margin Flow/Legend column), so the canvas fits with a small border.
_PAGE_MARGIN = 2 * CONTAINER_PAD  # 60, a whole grid multiple


def _nodes_from(placed: PlacedDiagram, skin: ProviderSkin) -> list[Node]:
    """Build the skinned ``Node`` list from the placed node boxes.

    Each node's role (which chooses the provider icon renderer) comes from its
    ``NodeSpec.role``; its coordinates come from the engine's placement."""
    role_of = {n.id: n.role for n in placed.spec.nodes}
    _net, zone = native_terms(skin.provider)
    return [
        Node(
            id=n.id,
            label=_skinned_label(n, zone),
            x=int(placed.nodes[n.id].x),
            y=int(placed.nodes[n.id].y),
            render=skin.renderers[role_of[n.id]],
            overlay=getattr(n, "overlay", None),
        )
        for n in placed.spec.nodes
    ]


def _skinned_label(spec_node, zone: str = "az") -> str:
    """Return the node's label, suffixed with its overlay term when it has one.

    The overlay marker's **label channel**: a ``standby`` peer reads
    ``app-az2-standby``, so the marker survives grayscale printing and
    colour-vision deficiency without repainting the pack glyph (which
    diagram-standards → *Icon Fidelity* forbids). The suffix stays inside the
    ``node-quote`` safe set ``[A-Za-z0-9_-]``, so no label needs quoting.
    """
    label = LABELS.get(spec_node.id, spec_node.id)
    if zone != "az":
        # Keep node names in the same words as their zone container
        # (``app-ad1`` inside ``ad-a1`` on OCI, ``app-zone1`` on GCP).
        label = label.replace("-az", f"-{zone}")
    overlay = getattr(spec_node, "overlay", None)
    return f"{label}-{overlay}" if overlay else label


def _boundaries_from(
    placed: PlacedDiagram,
    skin: ProviderSkin,
    labels: dict[str, str],
    style_kind: dict[str, str] | None = None,
) -> list[Boundary]:
    """Build the skinned ``Boundary`` list from the placed container boxes.

    The container box (x/y/w/h) comes from the engine; the concrete label
    (``labels`` keyed by container id) and the container style (keyed by the
    ``ContainerSpec.kind`` — account/vpc/az) come from the provider skin."""
    kind_of = {c.id: c.kind for c in placed.spec.containers}
    out: list[Boundary] = []
    for c in placed.spec.containers:
        box = placed.containers.get(c.id)
        if box is None:
            continue
        out.append(
            Boundary(
                id=c.id,
                label=labels[c.id],
                x=int(box.x),
                y=int(box.y),
                w=int(box.w),
                h=int(box.h),
                style=skin.container_styles[(style_kind or {}).get(kind_of[c.id], kind_of[c.id])],
                # The PRESENTED kind: the summary draws its vpc boxes as regions.
                kind=(style_kind or {}).get(kind_of[c.id], kind_of[c.id]),
            )
        )
    return out


def _edges_from(placed: PlacedDiagram) -> list[Edge]:
    """Build the ``Edge`` list from the placed edges (geometry-only; no skin)."""
    return [
        Edge(
            id=pe.spec.id,
            source=pe.spec.source,
            target=pe.spec.target,
            marker=pe.spec.marker,
            dashed=pe.spec.dashed,
            exit=pe.exit,
            entry=pe.entry,
            points=tuple((int(x), int(y)) for x, y in pe.points),
        )
        for pe in placed.edges
    ]


def _page_size(placed: PlacedDiagram) -> tuple[int, int]:
    """Derive ``(page_w, page_h)`` from the placed geometry extent + margin.

    Width fits the rightmost of (every container/node right edge, the
    right-margin Flow/Legend column); height fits the lowest footprint. The
    Flow/Legend boxes grow *taller* (wrap) at the pinned ``legend_w``; a generous
    height margin leaves room for them below their start y."""
    rights = [b.right for b in placed.containers.values()]
    rights += [b.x + b.w for b in placed.nodes.values()]
    rights.append(placed.legend_x + placed.legend_w)
    bottoms = [b.bottom for b in placed.containers.values()]
    bottoms += [b.y + b.h for b in placed.nodes.values()]
    page_w = int(max(rights)) + _PAGE_MARGIN
    page_h = int(max(bottoms)) + _PAGE_MARGIN
    return page_w, page_h


#: 1.10.6: the presentation the HA layout is SCORED against. The four providers
#: must share one geometry (``tests/test_ha_generator_parity.py``), so the layout
#: cannot see each provider's own captions; it sees one conservative
#: representative instead — the AWS container styles (left-aligned captions
#: after a group icon, the widest caption extent of the four) and the longest
#: caption any provider draws for each box. A route that clears these clears
#: every provider's real caption.
_REPRESENTATIVE_CAPTIONS = {
    "boundary-account": "Account 111122223333",
    "boundary-region-a": "region-primary (us-ashburn-1)",
    "boundary-region-b": "region-passive (us-phoenix-1)",
    "boundary-vpc-a": "vnet-primary",
    "boundary-vpc-b": "vnet-passive",
    "boundary-az-a1": "zone-a1",
    "boundary-az-a2": "zone-a2",
    "boundary-az-b1": "zone-b1",
    "boundary-az-b2": "zone-b2",
}


def _presented(spec, style_kind: dict[str, str] | None = None):
    """``spec`` carrying the representative presentation (see above)."""
    import dataclasses

    styles = mapping_container_styles("aws")
    return dataclasses.replace(
        spec,
        container_captions=tuple(
            sorted((c.id, _REPRESENTATIVE_CAPTIONS.get(c.id, c.id)) for c in spec.containers)
        ),
        container_styles=tuple(
            sorted((c.id, styles[(style_kind or {}).get(c.kind, c.kind)]) for c in spec.containers)
        ),
    )


#: The providers sharing the HA geometry.
_HA_PROVIDERS = ("aws", "azure", "gcp", "oci")


def _caption_plan(placed: PlacedDiagram, style_kind: dict[str, str] | None = None, **legend):
    """1.10.12 WS2: the Variant A caption plan, computed ONCE for all four skins.

    ``build_diagram`` re-routes an edge that strikes its own node caption, and
    the four providers' captions differ (``app-az1`` / ``app-zone1`` /
    ``app-ad1``), so planning per skin would fork the geometry the parity test
    pins. The plan is computed on the representative presentation instead: the
    widest node labels any skin draws (the longest zone term), the
    representative container captions and the AWS caption styles the layout is
    already scored against. A route that clears the widest caption clears every
    skin's caption; every skin then applies the same plan."""
    from rule_engine.layout.repair import _STUB_ICON_STYLE

    key = (
        tuple(sorted((k, b.x, b.y, b.w, b.h) for k, b in placed.nodes.items())),
        tuple(sorted((k, b.x, b.y, b.w, b.h) for k, b in placed.containers.items())),
        tuple((pe.spec.id, pe.exit, pe.entry, tuple(pe.points)) for pe in placed.edges),
        tuple(sorted((style_kind or {}).items())),
        repr(sorted(legend.items())),
    )
    if key in _PLAN_CACHE:
        return _PLAN_CACHE[key]
    zones = load_terminology().get("zone_label") or {}
    widest = max(_HA_PROVIDERS, key=lambda prov: (len(zones.get(prov, "AZ")), prov))
    _net, zone = native_terms(widest)
    stub = builtin_icon(_STUB_ICON_STYLE)
    nodes = [
        Node(
            id=n.id,
            label=_skinned_label(n, zone),
            x=int(placed.nodes[n.id].x),
            y=int(placed.nodes[n.id].y),
            render=stub,
            overlay=getattr(n, "overlay", None),
        )
        for n in placed.spec.nodes
    ]
    styles = mapping_container_styles("aws")
    boundaries = []
    for c in placed.spec.containers:
        box = placed.containers.get(c.id)
        if box is None:
            continue
        kind = (style_kind or {}).get(c.kind, c.kind)
        boundaries.append(
            Boundary(
                id=c.id,
                label=_REPRESENTATIVE_CAPTIONS.get(c.id, c.id),
                x=int(box.x),
                y=int(box.y),
                w=int(box.w),
                h=int(box.h),
                style=styles[kind],
                kind=kind,
            )
        )
    plan = caption_safe_plan(
        boundaries=boundaries,
        nodes=nodes,
        edges=_edges_from(placed),
        flow_lines=_skinned_flow(placed.spec.flow_lines, widest),
        legend_x=placed.legend_x,
        legend_w=placed.legend_w,
        **legend,
    )
    _PLAN_CACHE[key] = plan
    return plan


#: The representative plan depends only on the placed geometry, which is the
#: same for every skin; computed once per diagram per process.
_PLAN_CACHE: dict[tuple, object] = {}


def build_summary(skin: ProviderSkin, legacy: bool = False) -> str:
    """Build the <=12-node flow summary .drawio for ``skin``.

    The geometry is computed by ``layout(SUMMARY_SPEC)``; this only applies the
    provider skin (icons, region labels, container styles) and the provider
    title. ``legacy`` threads the ``--legacy`` flag to the layout pipeline so the
    retained ten-pass ``Legacy_Path`` can be selected; with the scored solver
    absent (Phase A) both routes produce byte-identical output."""
    placed = layout(_presented(SUMMARY_SPEC, {"vpc": "region"}), legacy=legacy, strict=True)
    region_labels = {
        "boundary-region-a": f"region-primary ({skin.region_primary})",
        "boundary-region-b": f"region-passive ({skin.region_passive})",
    }
    # The summary's two containers ARE the regions (``region-primary (…)``), so
    # they take the provider's Region style, not its network-boundary style.
    boundaries = _boundaries_from(placed, skin, region_labels, {"vpc": "region"})
    nodes = _nodes_from(placed, skin)
    edges = _edges_from(placed)
    page_w, page_h = _page_size(placed)
    title = (
        f"{skin.provider} ha-multiregion-summary — {skin.account_label} / "
        f"{skin.region_primary}+{skin.region_passive} | 2026-09-23 | v1"
    )
    return build_diagram(
        diagram_id=f"{skin.provider}-ha-summary",
        diagram_name=f"{skin.provider}-ha-multiregion-summary",
        title=title,
        boundaries=boundaries,
        nodes=nodes,
        edges=edges,
        flow_lines=_skinned_flow(placed.spec.flow_lines, skin.provider),
        legend_x=placed.legend_x,
        legend_w=placed.legend_w,
        page_w=page_w,
        page_h=page_h,
        caption_plan=_caption_plan(placed, {"vpc": "region"}),
        pinned_ids=(),  # layout()-routed edges, none hand-pinned
    )


def build_landscape(skin: ProviderSkin, legacy: bool = False) -> str:
    """Build the ~34-node landscape as-built .drawio for ``skin``.

    The geometry is computed by ``layout(LANDSCAPE_SPEC)``; this only applies the
    provider skin (icons, account/vpc/az labels, container styles) and title.
    ``legacy`` threads the ``--legacy`` flag to the layout pipeline (see
    :func:`build_summary`)."""
    placed = layout(_presented(LANDSCAPE_SPEC), legacy=legacy, strict=True)
    net, zone = native_terms(skin.provider)
    labels = {
        "boundary-account": skin.account_label,
        "boundary-region-a": f"region-primary {skin.region_primary}",
        "boundary-region-b": f"region-passive {skin.region_passive}",
        "boundary-vpc-a": f"{net}-primary",
        "boundary-vpc-b": f"{net}-passive",
        "boundary-az-a1": f"{zone}-a1",
        "boundary-az-a2": f"{zone}-a2",
        "boundary-az-b1": f"{zone}-b1",
        "boundary-az-b2": f"{zone}-b2",
    }
    boundaries = _boundaries_from(placed, skin, labels)
    nodes = _nodes_from(placed, skin)
    edges = _edges_from(placed)
    page_w, page_h = _page_size(placed)
    title = (
        f"{skin.provider} ha-multiregion-landscape — {skin.account_label} / "
        f"{skin.region_primary}+{skin.region_passive} | 2026-09-23 | v1"
    )
    return build_diagram(
        diagram_id=f"{skin.provider}-ha-landscape",
        diagram_name=f"{skin.provider}-ha-multiregion-landscape",
        title=title,
        boundaries=boundaries,
        nodes=nodes,
        edges=edges,
        flow_lines=_skinned_flow(placed.spec.flow_lines, skin.provider),
        legend_x=placed.legend_x,
        legend_y_flow=120,
        legend_y_legend=460,
        legend_w=placed.legend_w,
        # The landscape uses the ``standby`` overlay, so its Legend must document
        # it (overlay-legend-coverage).
        legend_lines=STANDARD_LEGEND_LINES + LANDSCAPE_LEGEND_EXTRA,
        page_w=page_w,
        page_h=page_h,
        caption_plan=_caption_plan(
            placed,
            legend_y_flow=120,
            legend_y_legend=460,
            legend_lines=STANDARD_LEGEND_LINES + LANDSCAPE_LEGEND_EXTRA,
        ),
        pinned_ids=(),  # layout()-routed edges, none hand-pinned
    )


def write_pair(skin: ProviderSkin, out_dir: Path, stem: str, legacy: bool = False) -> list[Path]:
    """Write both .drawio files of the pair; return the written paths.

    ``legacy`` threads the ``--legacy`` flag through to the layout pipeline."""
    out_dir.mkdir(parents=True, exist_ok=True)
    sp = out_dir / f"{stem}-summary.drawio"
    lp = out_dir / f"{stem}-landscape.drawio"
    sp.write_text(build_summary(skin, legacy=legacy), encoding="utf-8")
    lp.write_text(build_landscape(skin, legacy=legacy), encoding="utf-8")
    return [sp, lp]


def _first_diff_line(expected: str, actual: str) -> str:
    """Return a human-readable description of the first differing line.

    ``expected`` is the committed (on-disk) content; ``actual`` is the freshly
    regenerated content. The 1-based line number matches how an editor numbers
    the file, so a reviewer can jump straight to it."""
    exp_lines = expected.splitlines()
    act_lines = actual.splitlines()
    for i, (e, a) in enumerate(zip(exp_lines, act_lines, strict=False), start=1):
        if e != a:
            return f"line {i}: committed {e!r} != regenerated {a!r}"
    # No differing line within the shared prefix — one file is longer.
    if len(exp_lines) != len(act_lines):
        n = min(len(exp_lines), len(act_lines)) + 1
        longer = "regenerated" if len(act_lines) > len(exp_lines) else "committed"
        return f"line {n}: {longer} has extra content ({len(exp_lines)} vs {len(act_lines)} lines)"
    return "trailing bytes differ (no newline / whitespace at EOF)"


def _check_one(path: Path, regenerated: str, prog: str) -> bool:
    """Compare one committed .drawio against its regenerated content.

    Returns ``True`` when the file exists and matches byte for byte; otherwise
    prints a clear ``STALE: regenerate`` message naming the file and returns
    ``False``. Writes nothing."""
    if not path.exists():
        print(f"{prog}: STALE: regenerate {path} — committed file is missing", file=sys.stderr)
        return False
    committed = path.read_text(encoding="utf-8")
    if committed == regenerated:
        return True
    print(
        f"{prog}: STALE: regenerate {path} — {_first_diff_line(committed, regenerated)}",
        file=sys.stderr,
    )
    return False


def run_cli(
    skin: ProviderSkin,
    out_dir: Path,
    stem: str,
    prog: str,
    argv: Sequence[str] | None = None,
) -> int:
    """Shared CLI for every ``build_<provider>_ha_example.py`` wrapper.

    The four per-provider wrappers differ only in their ``ProviderSkin``, output
    directory, stem, and program name — the argument parsing, the two
    ``--stdout-*`` shortcuts, the ``--check`` freshness mode, and the
    write-both-files path are identical, so they live here once instead of being
    copy-pasted four times."""
    ap = argparse.ArgumentParser(prog=prog)
    ap.add_argument("--stdout-summary", action="store_true")
    ap.add_argument("--stdout-landscape", action="store_true")
    ap.add_argument(
        "--check",
        action="store_true",
        help="compare regenerated output byte-for-byte with the committed "
        "files without writing; exit non-zero if either is stale or missing",
    )
    ap.add_argument(
        "--legacy",
        action="store_true",
        help="route via the retained ten-pass rule-driven Legacy_Path instead "
        "of the (Phase C) scored solver; with the solver absent both paths "
        "produce byte-identical output (scored-router 1.8.0, Req 1.5)",
    )
    args = ap.parse_args(argv)
    if args.stdout_summary:
        sys.stdout.write(build_summary(skin, legacy=args.legacy))
        return 0
    if args.stdout_landscape:
        sys.stdout.write(build_landscape(skin, legacy=args.legacy))
        return 0
    if args.check:
        # Regenerate both diagrams in memory and compare against the committed
        # files; write nothing. Exit 0 only when BOTH match (R8.1).
        sp = out_dir / f"{stem}-summary.drawio"
        lp = out_dir / f"{stem}-landscape.drawio"
        summary_ok = _check_one(sp, build_summary(skin, legacy=args.legacy), prog)
        landscape_ok = _check_one(lp, build_landscape(skin, legacy=args.legacy), prog)
        if summary_ok and landscape_ok:
            print(f"{prog}: OK — committed summary and landscape are up to date")
            return 0
        return 1
    for p in write_pair(skin, out_dir, stem, legacy=args.legacy):
        print(f"{prog}: wrote {p}")
    return 0
