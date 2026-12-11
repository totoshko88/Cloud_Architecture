---
inclusion: always
---

# Provider Asset Packs & Icon Fallback

This steering document defines where each provider's **official icon asset pack** lives, how it is laid out, and the **fallback order** the engine uses when a specific service is not available as a built-in draw.io stencil. It complements `provider-profiles.md` (which maps the nine neutral resource types to built-in stencils) and `diagram-standards.md` (which forbids unresolved placeholder icons via the `icon-resolved` ERROR).

The built-in `mxgraph.*` stencil libraries cover the common services but lag the vendors' newest releases. Newer services — for example **AWS DevOps agent**, **AWS FinOps agent**, and **AWS Security agent** — have no built-in stencil yet. For those, the deterministic answer is to fall back to the vendor's official SVG (preferred) or PNG from the pack, never to an unresolved placeholder.

## Icon Resolution Order

For any specific service the engine resolves an icon in this fixed order:

1. **Built-in stencil** — a known `mxgraph.<lib>.*` id (editable, scalable). This is what `provider-profiles.md` / `mappings/<provider>-icons.yaml` provide for the nine neutral types and a small curated set of common services.
2. **Official asset file** — the vendor SVG (preferred) or PNG from the indexed pack, when no built-in stencil matches. Embed it in the `.drawio`/`.puml` source as an image node with correct alt text.
3. **Unresolved** — nothing matched. This is fail-honest: the generator must obtain an official asset before publishing, because a placeholder icon is an `icon-resolved` ERROR that blocks publication.

The Asset Index (`src/rule_engine/asset_index.py`, CLI `rule-engine-index-assets`) implements steps 1–3 and indexes a local directory of unpacked packs by a normalized service **slug** (lowercase, hyphenated, vendor/size/format decoration stripped), so `"AWS Security Agent"`, `"security-agent"`, and `"Security Agent"` resolve to the same entry.

## Per-Provider Icon Resolution (verified 2026-09-23)

Each provider's icon delivery mechanism was verified against the draw.io sources (`js/diagramly/sidebar/Sidebar-<Provider>.js`) and the official vendor packs. The five profiles resolve differently, and `mappings/<provider>-icons.yaml` reflects this:

| Provider | Mechanism | Style form | Notes |
| --- | --- | --- | --- |
| **aws** | Official AWS Architecture Icons SVG, embedded | `image;html=1;aspect=fixed;points=[];...;image=assets/vendor/aws-icons/<pack>/<Category>/48/<Name>_48.svg` (the engine inlines it as `image=data:image/svg+xml,...` plus `iconRef=<that path>`) | Since 1.10.2 `mappings/aws-icons.yaml` resolves every service and resource role to an SVG path in the Icon-package, never to a `mxgraph.aws4.resourceIcon` stencil. Containers still use the built-in group stencil: `shape=mxgraph.aws4.group` with `grIcon=mxgraph.aws4.group_account` (Account), `group_vpc2` (VPC — note the `2` suffix; `group_vpc` is wrong) and `group_aws_cloud_alt` (the outer AWS Cloud box). *Legacy:* `shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.<svc>` is the pre-1.10.2 form; it is still accepted in a hand-written diagram (checked against `mappings/aws4-icons.json`) but is no longer what the mapping emits. |
| **azure** | Built-in **azure2 image shapes** | `image;...;image=img/lib/azure2/<category>/<Name>.svg` | The legacy `mxgraph.azure.*` stencil library covered only ~3 of the 9 neutral types (the rest rendered as empty boxes), so Azure uses the current azure2 **file-path image shapes** instead. All 9 verified in `Sidebar-Azure2.js`. |
| **gcp** | Official icons (file-path), **product first, category fallback** | `image;...;image=assets/vendor/gcp-core/Unique Icons/<Product>/SVG/<Name>.svg` or `.../gcp-category/Category Icons/<Category>/SVG/<Name>.svg` | GCP resolves by a **source priority**: (1) the official **Core Product** icon (`core-products-icons.zip` → `gcp-core`) when the neutral type maps to a flagship product Google ships a dedicated 2025 icon for; (2) the official **Product Category** icon (`category-icons.zip` → `gcp-category`) otherwise. Both are official 2025 packs, referenced by file path. Currently 4 types resolve to a product icon (object_store, managed_sql, managed_k8s, llm_platform) and 5 to a category icon. **Correction:** the earlier note that `mxgraph.gcp2.*` has "no service stencils, only 9 structural shapes" is **wrong** — gcp2 defines **255 shapes** incl. per-service icons (e.g. `cloud_load_balancing`, `cloud_functions`, `cloud_pubsub`, `container_engine`, `cloud_sql`, `cloud_storage`, `key_management_service`, `cloud_machine_learning`), verified against the draw.io `app.asar` and confirmed by headless export. gcp2 is a **pre-2025** style, so it is the **last-resort fallback** (tier 3), used only where no official 2025 asset exists — never mixed with the 2025 icons by default. |
| **oci** | Custom stencils embedded from `OCI Library.xml` | `shape=stencil(...)` glyph (embedded stencil group), keyed by slug | OCI ships **no** built-in draw.io library and **no** `mxgraph.oci.*` namespace exists. The pack's `OCI Library.xml` holds `shape=stencil(...)` glyphs keyed by title; `fetch_assets.py` decodes them into `stencils.json` (slug → stencil XML) and the generator embeds the group into each node. The mapping (`mappings/oci-icons.yaml`) carries a self-contained OCI-red labelled-box `style` fallback per type. |
| **generic** | Base draw.io shapes | `rounded=...`, `shape=cylinder3`, etc. | Grayscale, no vendor library. |

**Neutral-type → GCP icon** (source per the product-first priority; `authoritative in `mappings/gcp-icons.yaml`). Product icons live under `assets/vendor/gcp-core/Unique Icons/<Product>/SVG/`; category icons under `assets/vendor/gcp-category/Category Icons/<Category>/SVG/`:

| Neutral type | Source | GCP icon |
| --- | --- | --- |
| `boundary` | category | Management Tools |
| `network_boundary` | category | Networking |
| `serverless_fn` | category | Serverless Computing |
| `object_store` | **product** | Cloud Storage |
| `managed_sql` | **product** | Cloud SQL |
| `message_queue` | category | Integration Services |
| `secrets_store` | category | Security Identity |
| `managed_k8s` | **product** | GKE |
| `llm_platform` | **product** | Vertex AI |

The GCP golden example additionally uses the **Apigee** product icon for its `api-gateway` node (the closest official product to API Gateway), which makes it visually distinct from the `load-balancer` node (Networking category) — the source's `image=` path is what carries this per-node choice, independent of the neutral-type table above.

### Image-style caveat (base64 vs file path)

In a **mapping** (and in any hand-written style) reference an image-shape icon (azure2, gcp, the AWS / brand SVGs) by **file path** (`image=<path under the asset root>`), never as an inline base64 data-URI. The **engine itself** inlines a `assets/vendor/...` SVG at build time: `diagram_layout.image_icon` emits `image=data:image/svg+xml,<b64>` (so the glyph renders in the draw.io editor, which cannot resolve a relative path) **together with** an `iconRef=<original path>` style token, and the linter accepts that pair as a resolved icon (`cli._icon_descriptor_for_style`). A bare `image=data:image/svg...` with **no** `iconRef=` is still an `icon-resolved` finding (`_UNRESOLVED_STYLE_MARKERS` in `cli.py`), because nothing records which asset it is, so it would block publication. When the asset file is missing at build time, `image_icon` keeps the plain `image=<path>` form and the asset-path guard / `rule-engine-verify-icon` flag it. Also: every `resources` entry in a mapping **must** keep a non-empty `style` key — `icon_resolver.resolve_icon()` raises an `AssetSourceError` if it is missing.

## Official Pack Sources

Packs are downloaded on demand into a local, **uncommitted** directory (the `.build-tools/` / `assets/` trees are git-ignored). Never commit vendor icon binaries.

| Provider | Pack | Download |
| --- | --- | --- |
| aws | AWS Architecture Icons | `https://d1.awsstatic.com/onedam/marketing-channels/website/public/shared/architecture-icon-release/` (current Icon-package ZIP) |
| azure | Azure Public Service Icons | `https://arch-center.azureedge.net/icons/Azure_Public_Service_Icons_V24.zip` |
| gcp | GCP Category Icons | `https://services.google.com/fh/files/misc/category-icons.zip` |
| gcp | GCP Core Product Icons | `https://services.google.com/fh/files/misc/core-products-icons.zip` |
| oci | OCI Style Guide for draw.io | `https://docs.oracle.com/iaas/Content/Resources/Assets/OCI-Style-Guide-for-Drawio.zip` |
| kubernetes | Kubernetes Icons Set (kubernetes/community) | `https://codeload.github.com/kubernetes/community/tar.gz/<pinned-commit>` (Apache-2.0 / CC-BY-4.0; icons under `icons/svg/{resources,control_plane_components,infrastructure_components}`) |

Vendor icon assets remain under their owners' trademark/usage terms; they are a build-time input, not redistributed by this repository.

### Pinned packs (digest-verified, HTTPS-only) — 1.7.0

Each provider entry in `mappings/asset-sources.yaml` carries a **Pack_Pin**: a
`sha256` and a `size` for the vendor archive. The Fetcher (`scripts/fetch_assets.py`)
enforces the pin so the bytes that are indexed are exactly the bytes that were
pinned — a tampered or silently-updated archive does not reach the index:

- **Pin required.** A provider with no `sha256`/`size` pin is refused; the error
  points at `--update-pins`. The Fetcher verifies the pin (streaming sha256 + size)
  before unpacking, and re-hashes a cached archive before reusing it.
- **HTTPS only.** The initial URL **and every redirect hop** must be HTTPS; a
  non-HTTPS hop is refused.
- **Atomic download, fresh unpack.** The archive is downloaded to a temp file and
  `os.replace`d into `<sha256>.zip` (the cache is keyed by digest); unpacking uses a
  staging directory with a zip-slip guard and swaps into place, so stale files from a
  previous pack never reach the index.
- **Index records the digest.** `mappings/icon-index.json` → `pack_summary` records
  the `sha256` of every pack, so the committed index states which bytes produced it.

**Updating pins.** `rule-engine-build-icon-sets --update-pins` is the documented,
one-step command that re-downloads each pack, writes its fresh `sha256`/`size` back
into `mappings/asset-sources.yaml`, and rebuilds `mappings/icon-index.json`. Run it
whenever a vendor refreshes a pack; committing the new pins + index is the record of
the change.

## Pack Layouts

The indexer understands these layouts (files ending `.svg` preferred, `.png` as raster fallback):

| Provider | Layout (under the unpacked root) |
| --- | --- |
| aws | `Architecture-Service-Icons_*/Arch_<Category>/<size>/Arch_<Service>_<size>.svg` and `Resource-Icons_*/Res_<Category>/<size>/Res_<Service>_<size>.svg` |
| azure | `Azure_Public_Service_Icons/Icons/<category>/NNNNN-icon-service-<Name>.svg` |
| gcp | `Category Icons/<Category>/SVG/<Name>-512-color.svg` (used for all 9 neutral types) and `Unique Icons/<Product>/SVG/<Name>-<size>-color.svg` (flagship products only; incomplete coverage) |
| oci | `OCI Style Guide for Drawio/OCI Library.xml` — a draw.io `<mxlibrary>` of `shape=stencil(...)` glyphs keyed by title (OCI ships stencils, not per-service SVGs and not a `mxgraph.oci.*` namespace) |

### OCI note

OCI has **no built-in draw.io library** and **no** `mxgraph.oci.*` namespace. Its glyphs come only from the custom `OCI Library.xml` in the pack, as `shape=stencil(...)` entries keyed by title. `fetch_assets.py` decodes them into `stencils.json` (slug → stencil XML) and the generator embeds the stencil group into each node. Where the library is not available, the OCI golden example uses self-contained OCI-red (`#F80000`) labelled boxes so the diagram still renders and reads correctly (see `examples/oci/`).

## Indexing & Resolving

```bash
# Build a manifest of every indexed asset (JSON, sorted, deterministic)
rule-engine-index-assets --root ./assets-src \
  --aws aws-icons --azure azure-icons --gcp gcp-core --oci oci-style \
  --out asset-index.json

# Resolve one specific service to its best icon (exit 1 if unresolved)
rule-engine-index-assets --root ./assets-src --aws aws-icons \
  --resolve aws "AWS Security Agent"

```

## Committed Icon Index & Init-time Build (icon standardisation)

Service icons are **standardised on the official bundles at initialisation**. The
init-time builder `rule-engine-build-icon-sets` (`src/rule_engine/build_icon_sets_cli.py`,
thin wrapper `scripts/build_icon_sets.py`):

1. **fetches** every pack in `mappings/asset-sources.yaml` (via `scripts/fetch_assets.py`),
   unpacking into the git-ignored `assets/vendor/` and decoding the OCI `<mxlibrary>`
   into `oci-stencils/stencils.json` (**218** slugs, incl. `cdn`, `dns`, `waf`);
2. **indexes** each pack's filename / library structure (`asset_index.build_icon_index`)
   and writes the committed **`mappings/icon-index.json`** — a `pack_summary` (per-provider
   slug count) plus a **`roles`** layer: each diagram role → its resolved official icon per
   provider.

Only the **index** is committed; the heavy vendor binaries stay uncommitted. So generators
and CI resolve a role→icon and verify wiring **without** the packs present, and a new or
renamed vendor icon is a **re-index** (`rule-engine-build-icon-sets`), not a code edit.
`--check` fails if the committed index is stale — a **blocking** CI gate after the asset
fetch since v1.6.1, run with `--allow-missing` so a pack that failed to download is
skipped with a warning rather than reported as stale; `--no-fetch` indexes
already-fetched packs; `--full` embeds the complete per-slug tables. The index is a pure
function of the pack contents: when several files normalise to one slug the indexer keeps
SVG over PNG, the base icon over a Dark/Light variant, then the 32px size, with a path
tie-break — never "whichever file the directory walk reached first".

**Roles.** `mappings/roles.yaml` is the single source of truth for role → per-provider
service query. It covers the nine neutral resource types plus presentation-only roles
(`cdn`, `dns`, `waf`, `lb`, `cache`). For GCP a role may declare `gcp` (product query,
resolved against `gcp-core`) and/or `gcp_category` (category fallback, against
`gcp-category`) — **product-first, category-fallback**, matching Google's docs taxonomy:
`docs.cloud.google.com` shows a flagship product's own icon, and a service without one
(e.g. **Cloud CDN**) its **category** icon (`categories/networking-color.svg`). OCI role
queries are the literal library slugs. `cache` has no dedicated OCI glyph and falls back to
the Autonomous DB family (a recorded gap).

**OCI source.** Use the draw.io `<mxlibrary>` (`OCI-Style-Guide-for-Drawio.zip`), which
carries an explicit `title` per stencil (the clean slugs) and embeds into `.drawio`. The
`OCI_Icons.pptx` is a slide deck of anonymous embedded images with no reliable title→image
mapping — a documented last-resort fallback only.

### draw.io-internal stencil manifests (aws4 + azure2)

AWS `mxgraph.aws4.*` ids and Azure `img/lib/azure2/*.svg` paths ship **inside the draw.io
app** (`app.asar`), not in a fetched pack — so a well-formed but non-existent id/path
(e.g. `img/lib/azure2/databases/Azure_Cache_Redis.svg` when the real file is
`Cache_Redis.svg`) renders as an **empty/broken icon** that the linter's `icon-resolved`
rule cannot see. Two committed manifests close this gap, extracted from a local draw.io
`app.asar` by `rule-engine-build-icon-sets` (via `rule_engine.azure2_shapes`):

- **`mappings/azure2-shapes.json`** — every valid `img/lib/azure2/*.svg` path.
- **`mappings/aws4-icons.json`** — every valid `mxgraph.aws4.*` id (asar-extracted **∪**
  the curated `aws-icons.yaml` ids, so ids the asar scan misses — `bedrock`,
  `group_account`, `group_vpc2` — are still covered).

`rule-engine-verify-icon` checks every `resIcon`/`grIcon` against `aws4-icons.json` and every
`img/lib/azure2/*` path against `azure2-shapes.json`; an unknown id/path is `unresolved`
(a broken icon), not skipped. Committing the *manifests* (not the app) lets CI verify without
draw.io present. They refresh whenever `rule-engine-build-icon-sets` runs on a machine with
draw.io installed; when the app is absent the existing manifests are kept. OCI embedded
stencils carry no `image=`/`resIcon=` token, so the build-time `OciStencilIcon` slug lookup
against `stencils.json` (a `KeyError` on a missing slug) is their verification point.

A third manifest, **`mappings/drawio-stencils.json`** (1.10.12), lists every other built-in `mxgraph.<lib>.<id>` stencil id the installed draw.io references, extracted from `app.asar` only (no curated additions). It is the **only** source `rule-engine-verify-icon --strict` accepts a plain built-in stencil from (a node styled `shape=mxgraph.ios7.icons.book` with no other icon ref): an id in the manifest is `resolved`; an id it lacks, or a missing manifest, leaves the node `unverified`. The vendor-neutral `mxgraph.flowchart.*` / `mxgraph.networks.*` families stay `generic-shape` refs checked against `generic-icons.yaml`.

### One merged mapping tree (`mappings/local/`, 1.10.12)

Every reader — `icon_resolver.resolve_icon`, `build_icon_index` (the `icon-index.json` roles layer), `rule-engine-check-asset-paths`, and reconcile — uses **one tree** (`rule_engine.mapping_tree`): the bundled mappings, then each existing overlay dir in order, `<bundled>/local/` and `<workspace>/mappings/local/`. An overlay file (`<provider>-icons.yaml` or `roles.yaml`) is **merged per key**: a local entry replaces only that `resources` / `containers` entry or that role, and every key the overlay does not mention keeps the bundled value, so a new engine's corrected styles still arrive. `rule-engine-init` **never copies or overwrites** `mappings/local/`.

**`mappings/local/` is the only supported way to add or override a workspace role.** The workspace's own top-level `mappings/*.yaml` are the copies `rule-engine-init` wrote; resolution never reads them. `rule-engine-build-icon-sets --check` and `rule-engine-check-asset-paths` print a WARNING naming every entry in those copies that the merged tree does not carry ("this edit has no effect; move it to `mappings/local/…`"), so a dead edit is never silent.

**The workspace root is the current directory, or `RULE_ENGINE_WORKSPACE` (1.21.0).** `<workspace>/mappings/local` means `<workspace_root>/mappings/local`, where `mapping_tree.workspace_root()` returns the `RULE_ENGINE_WORKSPACE` environment variable when it is set and non-empty, else the current directory, read on every call (the icon resolver's cache is keyed by it). Set the variable and a build script that depends on a workspace role runs from any directory. `RULE_ENGINE_ASSET_ROOT` (1.19.0) moves only the vendor icon FILES (`engine_assets.asset_root`, the embedder and the exporter), not this overlay; set both when the assets and the overlay live in the workspace and the script runs elsewhere. Without either, `resolve_icon` raises `UnresolvedTypeError` for the workspace-only role.

### Engine-bundled assets (1.10.12)

A glyph with no vendor source is authored in this repository and shipped inside the package (`rule_engine/engine_assets/`), never fetched. The first is the provider-neutral **`education`** role — a grayscale CC0 mortarboard (`engine_assets/education/mortarboard.svg`) declared on every profile and in `roles.yaml` (`asset:`, `source: bundled` in the index). Mappings keep the canonical path `assets/vendor/education/mortarboard.svg`; `engine_assets.locate_asset` resolves it to the workspace file when one exists, else the bundled copy, in the diagram embedder, the raster inliner and the asset-path guard. Both inliners take the image MIME from the file **bytes** (`engine_assets.sniff_mime`), so a PNG brand mark is inlined as `image/png` without an SVG wrapper. The AWS **`organizations`** role (`Arch_AWS-Organizations_48.svg`) is the org-level service glyph, distinct from the single-account `peer_account` glyph.

### Shared and near-identical glyphs (`glyph_family`, `badge`, 1.14.0)

A mapping entry may carry two optional keys. `glyph_family` names a group of glyphs that read as one at 48px (AWS `llm_platform`, `bedrock_agentcore`, `bedrock_guardrails` and `bedrock_kb` are family `bedrock`); without it the family is the drawn glyph itself, so two roles mapped to one SVG are always one family. `badge` is a short role tag (2–4 characters) that `build_diagram` draws on the node when another role of the same family shares the canvas. A role that has no dedicated glyph in the pack is marked `icon_provenance: shared`. Leave the base role of a family unbadged: one unbadged role reads by elimination. The `indistinguishable-role-glyphs` lint rule (WARNING) reports a canvas where two roles of one family still draw unbadged.

### Anti-patterns

- Do **not** hand-write a `shape=mxgraph.<lib>.<guess>` id and hope it resolves; an unknown stencil renders as an empty box (`icon-resolved` ERROR). Verify the id exists, or fall back to an official asset.
- Do **not** commit vendor icon binaries or the unpacked packs; index them from a local build directory instead. (The `mappings/icon-index.json` lookup table **is** committed; the binaries are not.)
- Do **not** substitute a look-alike icon for a missing service; use the correct official asset or leave it `unresolved` and obtain the right one.
- Do **not** hand-write an SVG path or OCI slug in a generator; resolve the role through `mappings/icon-index.json` so a wrong/missing icon is caught at index-build time.
- Do **not** reuse a role for a semantically different service (CDN as object-store, DNS as load-balancer); add a new role in `roles.yaml` and re-index.

## Adding Coverage For A New Service

1. Try the built-in stencil first (extend the curated table or `mappings/<provider>-icons.yaml` when the neutral type already covers it).
2. If none exists, download/refresh the provider pack, run `rule-engine-index-assets --resolve <provider> "<Service>"`, and embed the returned official SVG/PNG as an image node with alt text.
3. If the service is genuinely absent from the official pack too, record the gap rather than shipping a placeholder.

