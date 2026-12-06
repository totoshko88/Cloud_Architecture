# Contributing

Thanks for improving the Diagram & Inventory Rule Engine. This guide covers the
local dev setup, the checks that gate every change, and where to look when adding
a provider.

## Prerequisites

- **Python 3.11+** — the core and CLIs target `requires-python = ">=3.11"`; the
  code uses no newer language features, so any of 3.11, 3.12, 3.13 or 3.14 works
  (this is the CI test matrix; see [INSTALL.md](INSTALL.md)).
- A virtual environment is recommended so the console scripts land on your PATH.

## Dev setup

Install the engine editable, with the test/dev extras:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Runtime dependencies are just `jsonschema` and `PyYAML`; `pytest` and
`hypothesis` come from the `dev` extra and are not installed for downstream
consumers.

## Running the checks

These are exactly what CI runs (GitHub Actions `.github/workflows/ci.yml` and the
GitLab `.gitlab-ci.yml` lint/validate stages).

```bash
# Unit + property-based tests
pytest -q

# Lint every diagram and Markdown document (fail on CRITICAL/ERROR)
rule-engine-lint --all --fail-on error,critical

# Validate the golden examples against the Inventory Schema
rule-engine-validate-schema --schema schemas/inventory.schema.json --targets 'examples/**/*.json'
```

### Property-based tests

The suite includes property-based tests (`hypothesis`) that assert general rules
rather than examples — the order-independent `config_digest`, schema conformance,
icon-resolution invariants, and delta classification. They live in
`tests/test_*_property.py` and run as part of `pytest`.

### Pre-commit hooks (optional but recommended)

Run the same gates automatically before each commit:

```bash
pip install pre-commit
pre-commit install
pre-commit install --hook-type pre-push   # fast pytest subset before each push
pre-commit run --all-files   # one-off run over the whole tree (no tests)
```

## Regenerating examples and rasters

Every generated example has a builder in `scripts/build_*_example.py`, listed in
the one table `scripts/regen_examples.GENERATORS` (the freshness test imports the
same table). Regenerate everything, and re-export only the rasters whose source
changed, with:

```bash
make examples          # or: python scripts/regen_examples.py
make examples-check    # write nothing; fail if an example or raster is stale
```

The raster export needs the draw.io desktop CLI on `PATH`, and the OCI examples
need the stencil pack (`python scripts/fetch_assets.py --only oci`). A new
`build_*_example.py` must be added to `GENERATORS`, or
`tests/test_generators_fresh.py` fails.

## Adding a provider

A new provider is a **data** change, not a core-code change. Follow the ordered
runbook in [docs/add-a-provider.md](docs/add-a-provider.md): add a terminology row
to `profiles/terminology.yaml`, the container conventions and brand entry, the
read-only verb list, an icon mapping (`mappings/<provider>-icons.yaml`), and a
golden example — then run the Linter until it reports zero violations. The
`tests/test_terminology_source.py` guardrail asserts the steering table, the
terminology YAML, and the core modules stay in agreement.

## Releasing

The release is scripted in `scripts/release.py`; the `Makefile` wraps it.

1. Record changes under `## [Unreleased]` in `CHANGELOG.md` as you go.
2. Create the release branch, named exactly after the version:
   `git checkout -b 1.10.2`.
3. `make bump VERSION=1.10.2` rewrites every version pin
   (`rule_engine.version_pins.PINS`) and turns `[Unreleased]` into
   `## [1.10.2] - <today>`. Use `make bump-dry VERSION=1.10.2` to see the diff
   first. If there was no `[Unreleased]` section, fill in the placeholder the
   bump inserts; `publish` refuses to run while it is still there.
4. `make preflight` runs every CI gate and the test suite locally.
5. Run `pip install -e .` in the repo `.venv` so the installed metadata matches
   the bumped version (otherwise `test_package_version_matches_pyproject` fails).
6. Commit the release on the branch.
7. `make publish` pushes the branch, opens the PR (or reuses the open one), waits
   for the checks of the PR's current head, asks for confirmation, merges, then
   tags `v1.10.2` **on the merge commit** and pushes the tag. The tag push
   triggers `.github/workflows/release.yml`, which refuses a tag that is not on
   `main`. `make publish-dry` prints the commands without running them.
8. `make release-status` (read-only) shows the branch, PR, checks, merge commit,
   tags, the `release.yml` run and the next command.

`publish` is idempotent: after any failure (branch push, PR, red check, merge,
tag), fix the cause and run it again. It resumes at the first step not yet done
and never re-creates a PR, re-merges, or moves an existing tag. It restages the
git-ignored `src/rule_engine/_bootstrap` itself; a failed check is reported with
its run URL, so rerun it with `gh run rerun <id> --failed` and publish again.
`--skip-preflight` skips the local gate suite, which `publish` already skips when
CI is green on the PR head.
`--yes` skips the confirmation prompt; `--workers N` (or `RELEASE_PYTEST_WORKERS`)
caps the pytest workers of the gate suite (default `auto`; use a small number on a
shared machine); `--network-timeout SECONDS` (or `RELEASE_NETWORK_TIMEOUT`, default
120) bounds each network git/`gh` step, which runs with `GIT_TERMINAL_PROMPT=0`. After
a timeout (usually a credential or keychain prompt) or a failure after the merge,
fix the cause and run `python scripts/release.py publish --skip-preflight --yes`.
`bump` also moves the `SECURITY.md` supported row to the new minor.

If `git push` over SSH fails because no key is loaded, `publish` retries over
HTTPS through `gh auth git-credential`. To make plain `git push` work over HTTPS
too, run `gh auth setup-git` once.

## Complexity ratchet

`ruff` runs `C901` (McCabe) with `max-complexity` in `pyproject.toml` set to the
highest score in `src/` and `scripts/` at the time it was set. A new or edited
function above it fails CI. To lower it: find the current top with
`ruff check src scripts --select C901 --config 'lint.mccabe.max-complexity=0' --output-format concise`,
split or simplify those functions, then set `max-complexity` to the new maximum
in the same PR. Never raise it. Today it is 32 (`layout/base.py::_place_regional_columns`); the next hottest are `_place_loose_regional` (30) and `_wrap_external_bands`, `check_scope_placement`, `fit_boundary_captions` and `_admissible` (28 each).

## Commit conventions

- Keep the working tree lint-clean and tests green before committing.
- Stage specific files by name rather than `git add -A`.
- Vendor icon binaries and the unpacked asset packs (`assets/`, `.build-tools/`)
  are git-ignored — never commit them.
- Only create commits when the change is complete and verified.
