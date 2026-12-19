"""``rule-engine-draw`` — the Snapshot → diagram autogenerator command (Part J, J6).

This is the **command front-end** of the ``rule-engine-draw`` autogenerator
(release 1.10.0, ``.kiro/specs/provider-diagram-conventions``, Requirement 10,
closing ``docs/REVIEW.md`` gap **G8**). The translator half lives in
:mod:`rule_engine.draw` (task 7): it turns a committed inventory Snapshot into
the coordinate-free :class:`~rule_engine.layout.model.DiagramSpec`. This module
is task 8 (design J1/J6): it

1. builds that spec via :func:`rule_engine.draw.spec_from_snapshot`,
2. hands it to the *existing* ``layout()`` + ``build_diagram()`` pipeline for the
   ``.drawio`` — no new geometry, no new solver,
3. skins each node/container through the authoritative
   ``mappings/<provider>-icons.yaml`` (via :mod:`rule_engine.icon_resolver`), so
   a role → icon is resolved from committed data, never hand-written,
4. writes a companion ``.diagram.md`` with the required twelve frontmatter keys
   (``kb-frontmatter.md``) plus the ``diagram_class`` — and the
   ``summary_of`` / ``detailed_view`` cross-link for a ``summary`` / ``landscape``
   pair — so the triple is complete and a ``landscape`` is never
   ``orphan-landscape`` (Requirement 10.8), and
5. **best-effort** exports the raster via the existing exporter; a missing
   draw.io CLI is not fatal — the ``.drawio`` and the companion are always
   written, and the raster (task 9's full gate run) can be produced later.

Everything the command does is **deterministic and offline** (Decision D5,
Requirement 10.6): the spec is a stable-sort function of the Snapshot, the skin
is read from committed mappings, and the companion carries a fixed date/owner
rather than the wall clock, so two runs produce byte-identical ``.drawio`` and
``.diagram.md``.

The user-facing diagram types map onto the two lint classes
(``diagram-standards.md`` → "Choosing the diagram type after inventory"):
``context`` (C4 Context) / ``simple`` / ``summary`` are ``diagram_class: flow``;
``landscape`` is ``diagram_class: landscape``. A ``summary`` names its
``detailed_view`` (the paired landscape basename) and a ``landscape`` names its
``summary_of`` (the paired summary basename) so the sanctioned pair cross-links
both ways.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from rule_engine.callout_facts import Fact, parse_facts_block
from rule_engine.constants import PROVIDERS, is_boundary_container_style
from rule_engine.diagram_layout import (
    CONTAINER_PAD,
    ICON_SIZE,
    Boundary,
    Edge,
    Node,
    _style_attr,
    _xml_escape,
    build_diagram,
    overlay_suffix,
)
from rule_engine.draw import DrawError, SnapshotSplitRequired, spec_from_snapshot
from rule_engine.icon_resolver import (
    IconResolverError,
    UnresolvedTypeError,
    resolve_container,
    resolve_icon,
)
from rule_engine.layout.clarify import ClarifyRequired

try:  # package-relative when used as ``rule_engine.layout``
    from rule_engine.layout import PlacedDiagram, layout, membership_of
except ImportError:  # pragma: no cover - flat-module fallback
    from layout import PlacedDiagram, layout, membership_of  # type: ignore[no-redef]


__all__ = ["main", "generate"]


# Page margin past the rightmost/bottommost placed geometry (and past the
# right-margin Flow/Legend column), so the canvas fits with a small border —
# the same value the shipped HA generator uses.
_PAGE_MARGIN = 2 * CONTAINER_PAD  # 60, a whole grid multiple

#: The user-facing diagram types → the lint ``diagram_class`` they carry.
#: ``context`` is the C4 Context level (feedback Theme 2), a ``flow`` class.
#: ``c4-context`` / ``c4-container`` (1.11.0 WS4) are first-class C4 type names,
#: both mapping to the ``flow`` geometry class — C4 is a STYLE mode over flow,
#: not a new enforced diagram_class. ``context`` stays as an accepted alias of
#: ``c4-context`` (keeps the shipped --type context CLI contract).
_CLASS_OF = {
    "context": "flow",
    "simple": "flow",
    "summary": "flow",
    "landscape": "landscape",
    "c4-context": "flow",
    "c4-container": "flow",
    "access": "flow",
    "dataflow": "landscape",
}

#: A fixed date used for the companion frontmatter dates and the title, so the
#: generated triple is byte-identical across runs (Requirement 10.6 — no
#: wall-clock). Callers who want a real date edit the companion afterwards.
_STABLE_DATE = "2026-01-01"
_STABLE_NEXT_REVIEW = "2026-07-01"


# --------------------------------------------------------------------------- #
# Skin — role → icon and kind → container style, from the committed mappings.
# --------------------------------------------------------------------------- #


def _node_renderer(style_string: str):
    """Return an icon renderer that emits ``style_string`` verbatim.

    ``style_string`` is the authoritative draw.io style for the role, read from
    ``mappings/<provider>-icons.yaml`` via :func:`icon_resolver.resolve_icon`; it
    already carries the label / font tokens, so — unlike
    :func:`diagram_layout.builtin_icon` — this renderer does **not** re-append
    ``_LABEL_STYLE`` (that would duplicate the label tokens). The overlay suffix
    is appended so an overlay-marked node keeps its dashed outline + token.
    """

    def render(node: Node, parent_id: str) -> str:
        style = f"{style_string}{overlay_suffix(node)}"
        return (
            f'        <mxCell id="{node.id}" value="{_xml_escape(node.label)}" style="{_style_attr(style)}" '
            f'vertex="1" parent="{parent_id}">\n'
            f'          <mxGeometry x="{node.x}" y="{node.y}" '
            f'width="{ICON_SIZE}" height="{ICON_SIZE}" as="geometry" />\n'
            f"        </mxCell>\n"
        )

    return render


#: C4 box style (1.11.0 WS4) — reuses the sanctioned neutral external_system
#: look (dashed white box, grey stroke) so C4 diagrams carry no provider icon.
_C4_BOX_STYLE = (
    "rounded=1;whiteSpace=wrap;html=1;fillColor=#FFFFFF;strokeColor=#333333;"
    "fontColor=#333333;fontSize=12;verticalAlign=middle;align=center"
)


def _c4_box_renderer(tech: str):
    """Return a C4 renderer: a box labelled ``<name>\\n[Container: <tech>]`` with
    no provider icon (C4 Container grammar). ``tech`` is the node's role/tech
    shown in the stereotype line. The box reuses the neutral external_system
    style, so the diagram reads as C4 boxes, not cloud glyphs."""

    def render(node: Node, parent_id: str) -> str:
        label = (
            f"{_xml_escape(node.label)}&#10;[Container: {tech}]"
            if tech
            else _xml_escape(node.label)
        )
        return (
            f'        <mxCell id="{node.id}" value="{label}" style="{_C4_BOX_STYLE}" '
            f'vertex="1" parent="{parent_id}">\n'
            f'          <mxGeometry x="{node.x}" y="{node.y}" '
            f'width="{ICON_SIZE}" height="{ICON_SIZE}" as="geometry" />\n'
            f"        </mxCell>\n"
        )

    return render


#: Annotation block style (1.13.0, feedback G) — a labelled NON-service box for
#: an element that has no official provider glyph (e.g. "Bedrock Guardrails",
#: "MCP Connect Service"). It is a ``text;`` cell so ``node-count`` and
#: ``verify-icon --strict`` both skip it (they key off ``is_text_cell_style``),
#: and it carries ``kiroAnnotation=1`` so ``build_geometry`` records it as a
#: placeable edge endpoint (``check_structural_integrity`` treats it as placeable
#: — an edge may legally terminate on it). The visual is the sanctioned neutral
#: labelled-rectangle look (dashed white box, grey stroke), distinct from a C4
#: box only by the ``text;`` prefix + marker.
_ANNOTATION_BOX_STYLE = (
    "text;kiroAnnotation=1;html=1;whiteSpace=wrap;rounded=1;"
    "fillColor=#FFFFFF;strokeColor=#333333;fontColor=#333333;fontSize=12;"
    "verticalAlign=middle;align=center;dashed=1;dashPattern=4 4"
)


def _annotation_renderer():
    """Return a renderer for an annotation / non-service labelled block: a
    dashed titled box with no provider icon, emitted as a ``text;`` cell marked
    ``kiroAnnotation=1`` so it is skipped by node-count / verify-icon yet is a
    legal edge endpoint. Use for an element the inventory names but that has no
    official glyph (per the Icon Fidelity rule — never a look-alike icon)."""

    def render(node: Node, parent_id: str) -> str:
        return (
            f'        <mxCell id="{node.id}" value="{_xml_escape(node.label)}" '
            f'style="{_ANNOTATION_BOX_STYLE}" '
            f'vertex="1" parent="{parent_id}">\n'
            f'          <mxGeometry x="{node.x}" y="{node.y}" '
            f'width="{ICON_SIZE}" height="{ICON_SIZE}" as="geometry" />\n'
            f"        </mxCell>\n"
        )

    return render


def _label_of(node_spec) -> str:
    """A short, quote-free display label for a node (its slugged node id).

    ``NodeSpec.id`` is already the slug of the resource identity
    (``[a-z0-9_-]`` only), so it is a safe draw.io label. The node-label-length
    rule caps a service label at 4 words / 40 chars; a slug has no spaces and is
    truncated defensively so a very long arn-derived id does not trip it.
    """
    label = node_spec.id
    if len(label) > 40:
        label = label[:40].rstrip("-")
    return _wrap_slug(label)


def _labels_of(spec) -> dict[str, str]:
    """``{node id: display label}``: a label the spec carries (a grouped summary
    node, 1.21.0) wins over the slug of the node id."""
    given = dict(getattr(spec, "node_labels", ()) or ())
    return {n.id: given.get(n.id) or _label_of(n) for n in spec.nodes}


#: Longest caption line (chars) of a drawn slug label (1.13.0). 18 x 7.0px =
#: 126px, so the caption overhangs its 78px icon by 24px a side — inside the one
#: CONTAINER_PAD (30) every container keeps, never across the border
#: (``container-padding`` ``caption-outside-container``, an ERROR on a landscape).
#: At most two lines: the second line (+16px) still fits the caption band plus
#: the bottom pad the layout reserves below a row.
_SLUG_LINE_CHARS = 18


def _wrap_slug(label: str, width: int = _SLUG_LINE_CHARS, cap: int = 40) -> str:
    """Wrap a long slug onto two ``<br>``-joined lines of at most ``width``
    chars, breaking after the hyphen nearest the middle that keeps both lines
    within ``width`` (else hard at ``width``), so its caption stays inside the
    container that holds the icon. The text is cut to ``2 x width`` chars first,
    so the joined value (``<br>`` included) stays within the
    ``node-label-length`` ``cap``. A slug no longer than ``width`` is kept."""
    if len(label) <= width:
        return label
    text = label[: min(2 * width, cap - len("<br>"))].rstrip("-")
    best = None
    for i, ch in enumerate(text):
        if ch != "-":
            continue
        a, b = text[: i + 1], text[i + 1 :]
        if a and b and len(a) <= width and len(b) <= width:
            key = (abs(len(a) - len(b)), i)
            if best is None or key < best[0]:
                best = (key, a, b)
    if best is None:
        a, b = text[:width], text[width:]
    else:
        _key, a, b = best
    return f"{a}<br>{b}" if b else a


def _renderer_key(role: str, node_provider: str | None) -> str:
    """Key a renderer by role, or by role@provider for a foreign-profile node
    (1.11.0 WS3). A node with no provider override keys by its bare role, so
    every existing diagram's renderer map is byte-identical."""
    return role if not node_provider else f"{role}@{node_provider}"


def _skin_renderers(primary: str, nodes, style: str = "icon") -> dict[str, Any]:
    """Resolve one renderer per (role, effective-provider) used, via the mappings.

    ``nodes`` is the spec's node sequence (each carries ``role`` and an optional
    ``provider`` override). A node's effective provider is ``node.provider or
    primary`` (1.11.0 WS3): a Kubernetes workload inside an AWS diagram resolves
    its k8s glyph while every un-overridden node resolves the AWS glyph.

    ``style='icon'`` (default) resolves each (role, provider) to its glyph via
    the committed mapping — fail-honest (raises :class:`DrawError` naming the
    role) rather than drawing a look-alike. ``style='c4'`` ignores the icon and
    returns a C4 box renderer per role.
    """
    renderers: dict[str, Any] = {}
    for n in nodes:
        role = n.role
        eff_provider = getattr(n, "provider", None) or primary
        key = _renderer_key(role, getattr(n, "provider", None))
        if key in renderers:
            continue
        if style == "c4":
            renderers[key] = _c4_box_renderer(role)
            continue
        # 1.13.0 (feedback G): an ``annotation`` role is a NON-service labelled
        # block with no official glyph (Icon Fidelity: never a look-alike icon).
        # It renders as a dashed titled box marked ``kiroAnnotation=1`` — skipped
        # by node-count / verify-icon yet a legal edge endpoint. No icon is
        # resolved for it.
        if role == "annotation":
            renderers[key] = _annotation_renderer()
            continue
        try:
            resolved = resolve_icon(role, eff_provider)
        except IconResolverError as exc:
            raise DrawError(
                f"no icon for role {role!r} under provider {eff_provider!r}: {exc}"
            ) from exc
        renderers[key] = _node_renderer(resolved["style_string"])
    return renderers


_GROUPING_KINDS = frozenset(
    {"auto_scaling_group", "org_root", "org_unit", "management_group", "resource_group"}
)


def _container_style(kind: str, provider: str, cell_id: str = "") -> str:
    """Resolve the draw.io style for a container ``kind`` (account/vpc/az/subnet).

    The structural kinds map onto the profile's container conventions:
    an ``account`` boundary is the profile's ``boundary`` container style; a
    ``vpc`` is the ``network_boundary`` style; an ``az`` uses a level-specific
    style (``availability_domain``) WHEN the profile declares one — this is how
    the OCI profile expresses the official v24.2 nested palette (Compartment ⊃
    Region/VCN ⊃ Availability Domain), each level with its own fill/stroke.

    Providers that declare only the two canonical kinds (aws/azure/gcp/generic)
    have no ``availability_domain`` entry, so ``az`` FALLS BACK to
    ``network_boundary`` — their behaviour is unchanged. Read from
    ``mappings/<provider>-icons.yaml`` via :func:`icon_resolver.resolve_container`,
    so it is offline and authoritative.
    """
    preferred: tuple[str, ...]
    if kind == "account":
        preferred = ("boundary",)
    elif kind == "az":
        # Level-specific first, then the generic network boundary fallback.
        preferred = ("availability_domain", "network_boundary")
    elif kind == "region":
        preferred = ("region", "network_boundary")
    elif kind in ("subnet", "public_subnet"):
        # G40 (1.12.0): the AWS subnet-tier leaf kind. A profile that declares a
        # ``subnet`` / ``public_subnet`` container style (aws does) uses it; any
        # other profile falls back to the generic network boundary, so the kind
        # is default-inert for providers that do not model subnets.
        preferred = (kind, "network_boundary")
    elif kind in _GROUPING_KINDS:
        # 1.22.0: org / resource-group / Auto Scaling group boxes. A profile that
        # does not declare the kind falls back to its account-level boundary.
        preferred = (kind, "boundary")
    elif kind in ("peer_account", "external_cloud"):
        # Theme 20: a disjoint sibling peer boundary reads like an account-level
        # boundary (not a VPC). Prefer a profile-declared peer style if present,
        # else the profile's `boundary` style so a peer AWS account / peer cloud
        # gets a captioned account-like box.
        preferred = (kind, "boundary")
    else:  # vpc / anything else structural
        preferred = ("network_boundary",)

    # 1.13.0 item 15c / item 9: a leaf band kind shares its signature with the
    # primary account / a region box (the accepted ``grIcon=group_account`` /
    # neutral-dashed overlaps), so an engine-drawn peer/external/edge-lane box
    # carries an explicit ``kind=`` disambiguation token. ``classify_container_kinds``
    # then resolves it unambiguously — a ``peer_account`` is not read as the
    # primary ``account`` (so an external member inside it does not trip
    # ``external-in-account``), and a neutral ``edge_lane`` / ``external_cloud``
    # is not read as a region box. Additive: no shipped golden draws these kinds.
    _kind_token_for = frozenset({"peer_account", "external_cloud", "edge_lane"}) | _GROUPING_KINDS

    last_exc: Exception | None = None
    for map_kind in preferred:
        try:
            style = resolve_container(map_kind, provider)["style_string"]
            if "kind=" not in style and (
                map_kind in _kind_token_for
                # 1.19.0: a container style the detector would read as a node
                # under this id (azure subnet, oci region, ...) names its kind.
                or (cell_id and not is_boundary_container_style(cell_id, style))
            ):
                style = f"{style};kind={map_kind}"
            return style
        except UnresolvedTypeError as exc:
            # Only an ABSENT kind falls back; a declared-but-malformed entry
            # (AssetSourceError) is a profile defect and must surface.
            last_exc = exc
            continue
        except IconResolverError as exc:
            raise DrawError(
                f"no container style for kind {kind!r} under provider {provider!r}: {exc}"
            ) from exc
    raise DrawError(
        f"no container style for kind {kind!r} under provider {provider!r}: {last_exc}"
    ) from last_exc


# --------------------------------------------------------------------------- #
# Placed geometry → build_diagram building blocks (mirrors the HA generator).
# --------------------------------------------------------------------------- #


def _nodes_from(placed: PlacedDiagram, renderers: dict[str, Any]) -> list[Node]:
    role_of = {n.id: n.role for n in placed.spec.nodes}
    provider_of = {n.id: getattr(n, "provider", None) for n in placed.spec.nodes}
    overlay_of = {n.id: getattr(n, "overlay", None) for n in placed.spec.nodes}
    # 1.11.0 ITEM A: carry an explicit per-node scope override (NodeSpec.scope)
    # onto the render Node so it is emitted as a ``scope=`` token the
    # ``scope-placement`` lint reads. Unset -> None -> no token (byte-inert).
    scope_of = {n.id: getattr(n, "scope", None) for n in placed.spec.nodes}
    # 1.11.0 ITEM B: carry the external placement flag (NodeSpec.external) onto
    # the render Node so it is emitted as an ``external=1`` token the
    # ``scope-placement`` lint reads. Unset -> False -> no token (byte-inert).
    external_of = {n.id: bool(getattr(n, "external", False)) for n in placed.spec.nodes}
    label_of = _labels_of(placed.spec)
    return [
        Node(
            id=n.id,
            label=label_of[n.id],
            x=int(placed.nodes[n.id].x),
            y=int(placed.nodes[n.id].y),
            render=renderers[_renderer_key(role_of[n.id], provider_of[n.id])],
            overlay=overlay_of[n.id],
            scope=scope_of[n.id],
            external=external_of[n.id],
            # 1.14.0 (RE-FB-002): ``build_diagram`` keeps it (role token +
            # badge) only for a glyph family shared by two roles on the canvas.
            role=role_of[n.id],
            markers=tuple(getattr(n, "markers", ()) or ()),
            cluster=getattr(n, "cluster", None),
            label_side=getattr(n, "label_side", "bottom") or "bottom",
        )
        for n in placed.spec.nodes
        if n.id in placed.nodes
    ]


def _boundaries_from(
    placed: PlacedDiagram, provider: str, labels: Mapping[str, str]
) -> list[Boundary]:
    kind_of = {c.id: c.kind for c in placed.spec.containers}
    out: list[Boundary] = []
    for c in placed.spec.containers:
        box = placed.containers.get(c.id)
        if box is None:
            continue
        # 1.11.0 WS3: resolve each container's style under its OWN provider when
        # it declares one (hybrid diagrams), else the diagram's primary provider.
        # This is the owner's closed rule, data-driven: a managed orchestration
        # service in its own cloud (provider=aws) keeps the provider brand box,
        # while a foreign / self-hosted cluster (provider=kubernetes) resolves the
        # Kubernetes-blue #326CE5 box straight from kubernetes-icons.yaml. An
        # unset provider yields the primary verbatim, so the default is byte-inert.
        cell_provider = getattr(c, "provider", None) or provider
        out.append(
            Boundary(
                id=c.id,
                label=labels.get(c.id, c.id),
                x=int(box.x),
                y=int(box.y),
                w=int(box.w),
                h=int(box.h),
                style=_container_style(kind_of[c.id], cell_provider, c.id),
                kind=kind_of[c.id],
                markers=tuple(getattr(c, "markers", ()) or ()),
            )
        )
    return out


def _edges_from(placed: PlacedDiagram, style: str = "icon") -> list[Edge]:
    # 1.11.0 WS4: under C4 style every relationship is a DASHED labelled arrow
    # (the C4 notation for a relationship), regardless of the spec's own dashed
    # flag. For style='icon' the spec's dashed/peering flags are used verbatim,
    # so the default path stays byte-identical.
    c4 = style == "c4"
    return [
        Edge(
            id=pe.spec.id,
            source=pe.spec.source,
            target=pe.spec.target,
            marker=pe.spec.marker,
            dashed=pe.spec.dashed or c4,
            peering=pe.spec.peering,
            mode=pe.spec.mode,
            control=pe.spec.control,
            trunk=pe.spec.trunk,
            exit=pe.exit,
            entry=pe.entry,
            points=tuple((int(x), int(y)) for x, y in pe.points),
        )
        for pe in placed.edges
    ]


def _page_size(placed: PlacedDiagram) -> tuple[int, int]:
    rights = [b.x + b.w for b in placed.containers.values()]
    rights += [b.x + b.w for b in placed.nodes.values()]
    rights.append(placed.legend_x + placed.legend_w)
    bottoms = [b.y + b.h for b in placed.containers.values()]
    bottoms += [b.y + b.h for b in placed.nodes.values()]
    page_w = int(max(rights, default=800)) + _PAGE_MARGIN
    page_h = int(max(bottoms, default=600)) + _PAGE_MARGIN
    return page_w, page_h


# --------------------------------------------------------------------------- #
# .drawio + companion assembly
# --------------------------------------------------------------------------- #


def _account_label(provider: str, boundary_id: str) -> str:
    """A human-readable account/boundary label for the single account container."""
    return f"{provider} {boundary_id}"


def group_members_markdown(groups: Sequence[tuple[str, Sequence[str]]]) -> str:
    """``## Group members``: one bullet per group node of a grouped summary."""
    lines = ["## Group members", ""]
    lines += [f"- `{gid}`: {', '.join(members)}" for gid, members in groups]
    return "\n".join(lines)


def facts_markdown(facts: Sequence[Fact]) -> str:
    """``## Facts``: one bullet per sourced claim (1.24.0), the readable twin of ``facts:``."""
    lines = ["## Facts", ""]
    lines += [f"- {f.text} ([source]({f.source}), as of {f.as_of})" for f in facts]
    return "\n".join(lines)


def _load_facts(path: Path) -> tuple[Fact, ...]:
    """Read a JSON or YAML list of ``{text, source, as_of}`` rows (1.24.0)."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DrawError(f"cannot read facts file {path}: {exc}") from exc
    try:
        data = yaml.safe_load(text)  # JSON is YAML
    except yaml.YAMLError as exc:
        raise DrawError(f"facts file {path} is not valid JSON or YAML: {exc}") from exc
    facts, errors = parse_facts_block({"facts": data})
    if errors:
        raise DrawError(f"facts file {path}: {', '.join(errors)}")
    return facts


def build_drawio(
    snapshot_dir: Any,
    provider: str,
    diagram_type: str,
    basename: str,
    relationships: Sequence[Mapping[str, Any]] | None = None,
    assume: str = "auto",
    assumption_sink: list | None = None,
    style: str = "icon",
    topology: Mapping[str, Any] | None = None,
    group_sink: list | None = None,
) -> str:
    """Build the ``.drawio`` text for a Snapshot (spec → layout → build_diagram).

    ``group_sink`` (1.22.0) receives the ``(group id, members)`` pairs of a
    grouped summary, for the companion's member list.

    Deterministic and offline: the spec is a stable-sort function of the
    Snapshot, the skin is read from committed mappings, and the title carries a
    fixed date. Raises :class:`DrawError` / :class:`SnapshotSplitRequired` from
    the translator (an over-budget landscape emits no diagram).

    ``assume`` (1.11.0 WS5) runs the clarify gate on the spec before layout:
    ``ask`` / ``error`` raise :class:`ClarifyRequired` listing the assumptions;
    ``auto`` (default) collects them into ``assumption_sink`` (when given) and
    prints a one-line notice, then proceeds. The gate NEVER mutates the spec or
    the geometry, so the ``.drawio`` output is byte-identical regardless of
    policy — it only surfaces/records what the engine would assume.
    """
    from rule_engine.layout.clarify import clarify_gate

    spec = spec_from_snapshot(snapshot_dir, provider, diagram_type, relationships, topology)
    # 1.10.7: hand the engine the labels this skin will draw, so the Flow/Legend
    # clears a long slug caption that overhangs the rightmost icon.
    spec = dataclasses.replace(spec, node_labels=tuple(_labels_of(spec).items()))
    if group_sink is not None:
        group_sink.extend(spec.group_members)
    # 1.11.0 WS5: surface the spec's assumptions before drawing. Read-only.
    _assumptions = clarify_gate(spec, assume, sink=assumption_sink)
    if _assumptions and assume == "auto":
        print(
            f"rule-engine-draw: {len(_assumptions)} assumption(s) recorded "
            f"(see the companion Assumptions section)",
            file=sys.stderr,
        )
    placed = layout(spec)
    # 1.10.7: a layout the repair loop could not make oracle-clean is returned
    # degraded rather than raised; say so (the exit code is unchanged — the
    # linter is the publication gate and reports the same defects).
    for warning in placed.layout_warnings:
        print(f"rule-engine-draw: layout WARNING: {warning}", file=sys.stderr)

    renderers = _skin_renderers(provider, spec.nodes, style=style)
    nodes = _nodes_from(placed, renderers)
    edges = _edges_from(placed, style=style)

    # Container labels: the single account boundary the translator emits.
    boundary_id, region = _read_boundary_region(spec)
    labels = {"boundary-account": _account_label(provider, boundary_id)}
    labels.update(spec.container_captions)  # empty unless --topology (1.19.0)
    boundaries = _boundaries_from(placed, provider, labels)

    page_w, page_h = _page_size(placed)
    title = f"{provider} {diagram_type} — {boundary_id} / {region} | {_STABLE_DATE} | v1"

    return build_diagram(
        diagram_id=f"{provider}-{diagram_type}",
        diagram_name=basename,
        title=title,
        boundaries=boundaries,
        nodes=nodes,
        edges=edges,
        flow_lines=spec.flow_lines,
        legend_x=placed.legend_x,
        legend_w=placed.legend_w,
        # No explicit legend_lines: build_diagram names only the boundary kinds
        # actually drawn (legend_lines_for, 1.10.7) — an account-only diagram
        # carries no inner-boundary line.
        page_w=page_w,
        page_h=page_h,
        # 1.13.0 (task item 13): parent each node to the box the SPEC puts it
        # in, never to one it merely overlaps.
        membership=membership_of(placed),
        # Every edge here is layout()-routed, none hand-pinned: no false
        # "rerouted hand-pinned edges" warning (1.13.0 integration). A trunk
        # comb (1.23.0) is the exception: its shared bus must survive the
        # finishing passes, so those edges are named as pins.
        pinned_ids=tuple(e.id for e in edges if e.trunk),
        respect_pins=True if any(e.trunk for e in edges) else None,
    )


def _read_boundary_region(spec) -> tuple[str, str]:
    """Recover the (boundary_id, region) the translator baked into the title.

    ``spec.title`` is ``"<provider> <type> — <boundary> / <region>"`` (draw.py),
    so parse it back rather than re-reading the manifest — keeps this front-end
    a pure function of the spec the translator produced.
    """
    title = spec.title
    boundary_id, region = "boundary", "region"
    if "—" in title and "/" in title:
        after = title.split("—", 1)[1]
        left, _, right = after.partition("/")
        boundary_id = left.strip() or boundary_id
        region = right.strip() or region
    return boundary_id, region


def _companion_frontmatter(
    basename: str,
    provider: str,
    diagram_type: str,
    paired_basename: str | None,
    assumptions: Sequence[Any] = (),
    facts: Sequence[Fact] = (),
) -> dict[str, Any]:
    """Assemble the twelve required frontmatter keys plus the class cross-links.

    ``kb-frontmatter.md`` requires all twelve keys with non-empty values,
    ``status`` an enum, the two dates ISO-8601, ``tags`` 1–20 entries, and
    ``related_docs`` 0–20. ``diagram_class`` and the pairing key
    (``summary_of`` for a landscape, ``detailed_view`` for a summary) are added
    so the triple is complete and a landscape is not ``orphan-landscape``.
    """
    diagram_class = _CLASS_OF[diagram_type]
    # Deduplicate the tag list deterministically (diagram_type and diagram_class
    # coincide for a landscape) — tags must be 1–20 non-empty entries.
    tags: list[str] = []
    for tag in (provider, diagram_type, diagram_class, "autogenerated"):
        if tag not in tags:
            tags.append(tag)
    fm: dict[str, Any] = {
        "id": f"{basename}-v1",
        "title": f"{provider} {diagram_type} — autogenerated",
        "kb_namespace": "cloud-architecture",
        "section": "generated-diagrams",
        "category": "diagram",
        "status": "draft",
        "updated": _STABLE_DATE,
        "owner": "platform-engineering",
        "author": "rule-engine-draw",
        "next_review_date": _STABLE_NEXT_REVIEW,
        "diagram_class": diagram_class,
        "tags": tags,
        "related_docs": [],
    }
    # Theme 2: a C4 Context companion declares diagram_type=context so the
    # diagram-type taxonomy reads it and ip-range (scoped to network/infra/
    # deployment or the landscape class) correctly does NOT evaluate it. Only
    # emitted for context; simple/summary/landscape are byte-unchanged.
    if diagram_type == "context":
        fm["diagram_type"] = "context"
    # A landscape MUST cross-link a flow summary or it is orphan-landscape (an
    # ERROR). When no explicit pair was given, derive a summary basename so the
    # standalone landscape is still publication-eligible; the reader is pointed
    # at the summary the operator is expected to generate alongside it.
    pair = paired_basename
    if diagram_type == "landscape" and not pair:
        pair = _paired_summary_basename(basename)
    if pair:
        if diagram_type == "landscape":
            fm["summary_of"] = pair
        elif diagram_type == "summary":
            fm["detailed_view"] = pair
        fm["related_docs"] = [f"{pair}.diagram.md"]
    # 1.11.0 WS5: a machine-readable manifest of the assumptions `auto` applied,
    # mirroring the human `## Assumptions` body section. One `kind:target` entry
    # per assumption, so a KB reader (or the reconcile gate) can tell a stated
    # fact from a guess without parsing prose. Emitted ONLY when non-empty, so a
    # fully-specified spec leaves the frontmatter byte-identical.
    if assumptions:
        fm["recorded_assumptions"] = [f"{a.kind.value}:{a.target_id}" for a in assumptions]
    # 1.24.0: the sourced claims callouts may state (``fact-unsourced``); only when given.
    if facts:
        fm["facts"] = list(facts)
    return fm


def _paired_summary_basename(basename: str) -> str:
    """Derive the paired flow-summary basename for a landscape ``basename``.

    Prefers a ``landscape`` → ``summary`` substitution when the token is present;
    otherwise appends ``-summary`` so the cross-link is always a non-empty stem
    distinct from the landscape's own basename.
    """
    if "landscape" in basename:
        return basename.replace("landscape", "summary")
    return f"{basename}-summary"


def _yaml_frontmatter(fm: Mapping[str, Any]) -> str:
    """Render the frontmatter mapping as a deterministic YAML block.

    Hand-rendered (rather than ``yaml.safe_dump``) so key order and list styling
    are fixed across runs and PyYAML versions — the companion must be
    byte-identical for the same inputs (Requirement 10.6).
    """
    lines: list[str] = ["---"]
    # Emit scalar keys first in a fixed order, then the two list keys last, so a
    # cross-link (summary_of / detailed_view) sits with the scalars.
    scalar_order = [
        "id",
        "title",
        "kb_namespace",
        "section",
        "category",
        "status",
        "updated",
        "owner",
        "author",
        "next_review_date",
        "diagram_class",
        "diagram_type",
        "summary_of",
        "detailed_view",
    ]
    for key in scalar_order:
        if key in fm:
            lines.append(f"{key}: {fm[key]}")
    for key in ("tags", "related_docs"):
        value = fm.get(key, [])
        if value:
            lines.append(f"{key}:")
            for item in value:
                lines.append(f"  - {item}")
        else:
            lines.append(f"{key}: []")
    # 1.11.0 WS5: recorded_assumptions is emitted ONLY when present (a
    # fully-specified spec never sets it), so the key is absent from every
    # pre-WS5 companion and those stay byte-identical.
    if fm.get("recorded_assumptions"):
        lines.append("recorded_assumptions:")
        for item in fm["recorded_assumptions"]:
            lines.append(f"  - {item}")
    # 1.24.0: ``facts:`` only when the caller supplied rows (companions without stay unchanged).
    if fm.get("facts"):
        lines.append("facts:")
        for fact in fm["facts"]:
            lines.append(f"  - text: {json.dumps(fact.text, ensure_ascii=False)}")
            lines.append(f"    source: {json.dumps(fact.source)}")
            lines.append(f"    as_of: {fact.as_of}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def _companion_body(provider: str, diagram_type: str, basename: str) -> str:
    """The four required sections, each 100–200 words (kb-frontmatter.md)."""
    diagram_class = _CLASS_OF[diagram_type]
    overview = (
        f"This diagram was produced by the rule-engine-draw autogenerator from a "
        f"committed {provider} inventory snapshot. It is a {diagram_type} view, "
        f"which the linter treats as the {diagram_class} class. The autogenerator "
        f"resolves every enumerated resource to one of the sixteen diagram roles "
        f"through the shared role mapper, assigns each node a lane in the fixed "
        f"lane order, and derives the account boundary from the snapshot manifest. "
        f"No coordinate is placed by hand: the coordinate-free specification is "
        f"handed to the existing layout and build pipeline, which places every "
        f"node on the grid, sizes the account boundary with padding, chooses "
        f"contact points, and routes each supplied relationship in its own "
        f"corridor. Because the generator reads only committed snapshot files and "
        f"uses a stable sort, two runs on the same snapshot produce a "
        f"byte-identical drawing. This companion is a first-pass draft: review "
        f"the roles, edit relationships, and promote the status before it is "
        f"published to the knowledge base as a reviewed reference artifact today."
    )
    main = (
        f"Each node carries an official {provider} icon resolved from the "
        f"committed icon mappings, so no look-alike glyph is ever substituted for "
        f"a distinct service. A resource whose type resolves to no diagram role is "
        f"skipped rather than drawn with the wrong icon, and no relationship is "
        f"invented: edges appear only when a relationships file is supplied, so an "
        f"unconnected node surfaces as a node-connectivity warning rather than a "
        f"fabricated dependency. A {diagram_class}-class drawing covers the "
        f"in-scope resources for its type; a landscape draws every role-bearing "
        f"resource on one canvas so the reconcile gate confirms nothing was "
        f"silently dropped. The title cell encodes the provider, workload, "
        f"boundary, region, date, and version. The legend documents the solid and "
        f"dashed line meanings and the boundary conventions, and the numbered flow "
        f"list, when present, describes each ordered step so the edges stay "
        f"readable without long labels crowding the icons on the canvas here."
    )
    trouble = (
        "If the export step reports that the draw.io command-line tool is "
        "missing, the drawing and this companion are still written; only the "
        "raster is skipped, and it can be produced later with the packaged "
        "exporter. A node-connectivity warning is expected whenever no "
        "relationships file was supplied, because the autogenerator never "
        "fabricates an edge; add a relationships file to connect the nodes. An "
        "orphan-landscape error means the summary cross-link is missing; the "
        "generator writes it automatically for a paired run, so regenerate the "
        "pair together. A container-padding finding indicates a node drifted "
        "against the boundary; regenerate rather than hand-nudge, since the "
        "layout is deterministic. If a role has no resolved icon for this "
        "provider, the run fails honestly naming the role instead of drawing a "
        "placeholder, so add the icon mapping and rebuild the icon index first."
    )
    see_also = (
        f"This artifact is one of the mandatory triple: the drawing source named "
        f"{basename}.drawio, its exported raster, and this companion document. "
        f"For the role-to-lane assignment and the snapshot-to-specification "
        f"translation, see the autogenerator core module and the provider "
        f"diagram conventions specification that introduced it. The class-aware "
        f"severities that judge this drawing are defined in the diagram lint "
        f"ruleset, and the frontmatter contract this document satisfies is in the "
        f"knowledge-base frontmatter steering rules. The fixed lane order, the "
        f"container nesting and padding rules, and the numbered flow legend "
        f"convention are all defined in the diagram standards steering document. "
        f"For the read-only inventory collection that produced the source "
        f"snapshot, and the reconcile gate that confirms this drawing covers it, "
        f"see the inventory standards and the reconciliation gate documentation "
        f"maintained alongside the other packaged rule-engine gates in this repo."
    )
    return (
        f"# {provider} {diagram_type} — autogenerated\n\n"
        f"## Overview\n\n{overview}\n\n"
        f"## Main Content\n\n{main}\n\n"
        f"## Troubleshooting\n\n{trouble}\n\n"
        f"## See Also\n\n{see_also}\n"
    )


def build_companion(
    provider: str,
    diagram_type: str,
    basename: str,
    paired_basename: str | None = None,
    assumptions: Sequence[Any] = (),
    facts: Sequence[Fact] = (),
) -> str:
    """Build the full companion ``.diagram.md`` text (frontmatter + four sections).

    ``assumptions`` (1.11.0 WS5) — the applied-assumption records from the
    clarify gate. When non-empty they add a ``recorded_assumptions:`` frontmatter
    key (machine-readable manifest). Empty ⇒ byte-identical to the pre-WS5 output.
    ``facts`` (1.24.0) adds the ``facts:`` block; empty ⇒ byte-identical.
    """
    fm = _companion_frontmatter(
        basename, provider, diagram_type, paired_basename, assumptions, facts
    )
    return _yaml_frontmatter(fm) + "\n" + _companion_body(provider, diagram_type, basename)


# --------------------------------------------------------------------------- #
# Relationships input
# --------------------------------------------------------------------------- #


def _load_relationships(path: Path) -> list[Mapping[str, Any]]:
    """Load a JSON or YAML list of ``{source, target, label}`` mappings.

    Raises :class:`DrawError` when the file cannot be read/parsed or is not a
    list of mappings. ``label`` is optional (the translator falls back to a
    numeric marker).
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DrawError(f"cannot read relationships file {path}: {exc}") from exc
    data: Any
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        try:
            import yaml

            data = yaml.safe_load(text)
        except Exception as exc:  # noqa: BLE001 - surface any parse failure
            raise DrawError(f"relationships file {path} is not valid JSON or YAML: {exc}") from exc
    if not isinstance(data, list) or not all(isinstance(r, Mapping) for r in data):
        raise DrawError(
            f"relationships file {path} must be a list of {{source, target, label}} mappings"
        )
    return list(data)


# --------------------------------------------------------------------------- #
# Public generate() + CLI
# --------------------------------------------------------------------------- #


def _load_topology(path: Path) -> Mapping[str, Any]:
    """Read a topology file (JSON object ``{containers, members}``)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DrawError(f"cannot read topology file {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise DrawError(f"topology file {path} must be a JSON object")
    return data


def generate(
    snapshot_dir: Any,
    provider: str,
    diagram_type: str,
    out_basename: Any,
    relationships: Sequence[Mapping[str, Any]] | None = None,
    *,
    export: bool = True,
    drawio: str = "drawio",
    assume: str = "auto",
    style: str = "icon",
    topology: Mapping[str, Any] | None = None,
    summary: bool = True,
    facts: Sequence[Fact] = (),
) -> dict[str, Any]:
    """Write the ``.drawio`` + companion (+ best-effort raster) for a Snapshot.

    A ``landscape`` also gets its paired flow ``summary`` (1.20.0): the existing
    ``summary`` type drawn from the same Snapshot, written next to it under the
    basename the landscape's ``summary_of`` names, with ``detailed_view`` back at
    the landscape. ``summary=False`` writes the landscape alone.

    ``out_basename`` is a path stem (a directory + basename): the diagram is
    written to ``<out_basename>.drawio`` and the companion to
    ``<out_basename>.diagram.md``. Returns a dict recording which files were
    written and whether the raster export happened. Raster export is best-effort
    (Requirement 10.9 note): a missing draw.io CLI leaves ``raster=None`` but the
    ``.drawio`` and companion are always written.
    """
    out_basename = Path(out_basename)
    basename = out_basename.name

    _assumptions: list = []
    _groups: list = []
    drawio_text = build_drawio(
        snapshot_dir,
        provider,
        diagram_type,
        basename,
        relationships,
        assume=assume,
        assumption_sink=_assumptions,
        style=style,
        topology=topology,
        group_sink=_groups,
    )
    companion_text = build_companion(
        provider, diagram_type, basename, assumptions=_assumptions, facts=facts
    )
    # 1.22.0: a grouped summary lists the members of each group node.
    if _groups:
        companion_text = (
            companion_text.rstrip("\n") + "\n\n" + group_members_markdown(_groups) + "\n"
        )
    # 1.11.0 WS5: record applied assumptions as a structured companion section.
    # Appended only when non-empty, so a fully-specified spec leaves the
    # companion byte-identical.
    if _assumptions:
        from rule_engine.layout.clarify import format_assumptions_markdown

        companion_text = (
            companion_text.rstrip("\n") + "\n\n" + format_assumptions_markdown(_assumptions) + "\n"
        )

    if facts:
        companion_text = companion_text.rstrip("\n") + "\n\n" + facts_markdown(facts) + "\n"

    # Build the paired summary BEFORE writing anything, so a summary that
    # cannot be drawn leaves no half-written pair.
    summary_basename = _paired_summary_basename(basename)
    summary_texts: tuple[str, str] | None = None
    if summary and diagram_type == "landscape":
        summary_texts = (
            build_drawio(
                snapshot_dir,
                provider,
                "summary",
                summary_basename,
                relationships,
                assume=assume,
                style=style,
                topology=topology,
            ),
            build_companion(provider, "summary", summary_basename, basename),
        )

    out_basename.parent.mkdir(parents=True, exist_ok=True)
    drawio_path = out_basename.with_name(f"{basename}.drawio")
    companion_path = out_basename.with_name(f"{basename}.diagram.md")
    drawio_path.write_text(drawio_text, encoding="utf-8")
    companion_path.write_text(companion_text, encoding="utf-8")

    result: dict[str, Any] = {
        "drawio": str(drawio_path),
        "companion": str(companion_path),
        "raster": None,
        "raster_error": None,
        "summary": None,
    }
    written = [drawio_path]
    if summary_texts is not None:
        summary_path = out_basename.with_name(f"{summary_basename}.drawio")
        summary_companion = out_basename.with_name(f"{summary_basename}.diagram.md")
        summary_path.write_text(summary_texts[0], encoding="utf-8")
        summary_companion.write_text(summary_texts[1], encoding="utf-8")
        result["summary"] = {"drawio": str(summary_path), "companion": str(summary_companion)}
        written.append(summary_path)

    if export:
        for path in written:
            try:
                from rule_engine.export_raster import export_one

                png = export_one(path, repo_root=None, drawio=drawio)
            except Exception as exc:  # noqa: BLE001 - export is best-effort
                # A missing/failed draw.io CLI (or a missing vendor asset) never
                # blocks the .drawio + companion; the raster is task 9's gate run.
                if path == drawio_path:
                    result["raster_error"] = f"{type(exc).__name__}: {exc}"
                break
            if path == drawio_path:
                result["raster"] = str(png)
            else:
                result["summary"]["raster"] = str(png)

    return result


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point: ``rule-engine-draw``.

    Usage::

        rule-engine-draw --snapshot inventory-aws-… --provider aws \\
            --type landscape --out examples/aws/10-generated
        rule-engine-draw --snapshot <dir> --provider aws --type summary \\
            --out <stem> --relationships rels.json

    Exit codes:
      0 — the ``.drawio`` and companion were written (raster best-effort).
      2 — a usage / generation error (unknown provider/type, unreadable
          snapshot, an over-budget landscape that must be split, or a role with
          no resolved icon). Nothing partial is published.
    """
    ap = argparse.ArgumentParser(
        prog="rule-engine-draw",
        description="Autogenerate a diagram triple (.drawio + .diagram.md + "
        "best-effort raster) from a committed inventory Snapshot.",
    )
    ap.add_argument(
        "--snapshot", required=True, help="path to the committed inventory-* Snapshot folder"
    )
    ap.add_argument(
        "--provider",
        required=True,
        choices=sorted(PROVIDERS),
        help="provider profile of the Snapshot",
    )
    ap.add_argument(
        "--type",
        required=True,
        dest="diagram_type",
        choices=(
            "context",
            "simple",
            "summary",
            "landscape",
            "c4-context",
            "c4-container",
            "access",
            "dataflow",
        ),
        help="diagram type: context / c4-context (C4 Context) and "
        "c4-container are flow-class; simple / summary are flow; "
        "access is a flow-class principal→policy→resource graph; "
        "dataflow is a landscape-class data-flow audit view; "
        "landscape is landscape-class",
    )
    ap.add_argument(
        "--out",
        required=True,
        dest="out_basename",
        help="output path stem; writes <out>.drawio and <out>.diagram.md",
    )
    ap.add_argument(
        "--relationships",
        default=None,
        help="optional JSON/YAML file: a list of {source, target, label} edges to draw",
    )
    ap.add_argument(
        "--topology",
        default=None,
        help="optional JSON file from `rule-engine-ingest --topology`: nests the "
        "nodes in region / VPC / subnet containers (default: one flat account box)",
    )
    ap.add_argument(
        "--facts",
        default=None,
        help="optional JSON/YAML file: a list of {text, source, as_of} rows; written to the "
        "companion `facts:` block and a `## Facts` section (1.24.0, fact-unsourced)",
    )
    ap.add_argument(
        "--no-export",
        action="store_true",
        help="skip the best-effort raster export (write only the .drawio and companion)",
    )
    ap.add_argument(
        "--no-summary",
        action="store_true",
        help="for --type landscape, do not also write the paired summary diagram "
        "(<out> with 'landscape' replaced by 'summary', else '<out>-summary')",
    )
    ap.add_argument(
        "--drawio",
        default="drawio",
        help="path to the draw.io CLI for raster export (default: 'drawio' on PATH)",
    )
    ap.add_argument(
        "--assume",
        default="auto",
        choices=("ask", "auto", "error"),
        help="clarify-gate policy (1.11.0 WS5): ask halts and lists "
        "the spec's assumptions; auto (default) records them and "
        "proceeds; error fails the build if any assumption exists",
    )
    ap.add_argument(
        "--style",
        default="icon",
        choices=("icon", "c4"),
        help="render style (1.11.0 WS4): icon (default) draws "
        "provider glyphs; c4 draws C4 boxes ([Container: role]) with "
        "no provider icon",
    )
    args = ap.parse_args(list(sys.argv[1:] if argv is None else argv))

    relationships: list[Mapping[str, Any]] | None = None
    if args.relationships:
        try:
            relationships = _load_relationships(Path(args.relationships))
        except DrawError as exc:
            print(f"rule-engine-draw: {exc}", file=sys.stderr)
            return 2

    topology: Mapping[str, Any] | None = None
    if args.topology:
        try:
            topology = _load_topology(Path(args.topology))
        except DrawError as exc:
            print(f"rule-engine-draw: {exc}", file=sys.stderr)
            return 2

    facts: tuple[Fact, ...] = ()
    if args.facts:
        try:
            facts = _load_facts(Path(args.facts))
        except DrawError as exc:
            print(f"rule-engine-draw: {exc}", file=sys.stderr)
            return 2

    try:
        result = generate(
            args.snapshot,
            args.provider,
            args.diagram_type,
            args.out_basename,
            relationships,
            export=not args.no_export,
            drawio=args.drawio,
            assume=args.assume,
            style=args.style,
            topology=topology,
            summary=not args.no_summary,
            facts=facts,
        )
    except SnapshotSplitRequired as exc:
        print(f"rule-engine-draw: {exc}", file=sys.stderr)
        return 2
    except DrawError as exc:
        print(f"rule-engine-draw: {exc}", file=sys.stderr)
        return 2
    except ClarifyRequired as exc:
        # 1.11.0 WS5: --assume ask/error halts before drawing and lists the
        # spec's assumptions for the owner to resolve.
        print(f"rule-engine-draw: {exc}", file=sys.stderr)
        for a in exc.assumptions:
            print(
                f"  - {a.kind.value} on {a.target_id}: {a.question} [default: {a.default}]",
                file=sys.stderr,
            )
        return 3

    print(f"rule-engine-draw: wrote {result['drawio']}")
    print(f"rule-engine-draw: wrote {result['companion']}")
    if result["summary"]:
        print(f"rule-engine-draw: wrote {result['summary']['drawio']}")
        print(f"rule-engine-draw: wrote {result['summary']['companion']}")
    if result["raster"]:
        print(f"rule-engine-draw: wrote {result['raster']}")
    elif result["raster_error"]:
        print(
            f"rule-engine-draw: raster export skipped ({result['raster_error']})",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
