"""``RULE_ENGINE_ASSET_ROOT`` (1.19.0, FB-13): vendor assets resolve from an
explicit root, without a ``chdir``, and the default is unchanged.

The tests build their own asset tree in ``tmp_path`` so they pass with no
fetched icon packs (as the CI fast jobs run).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from rule_engine import diagram_layout, export_raster
from rule_engine.engine_assets import ASSET_ROOT_ENV, asset_root, locate_asset

REL = "assets/vendor/test-pack/Icon.svg"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>'


def _tree(root: Path) -> Path:
    f = root / REL
    f.parent.mkdir(parents=True)
    f.write_bytes(SVG)
    return f


@pytest.fixture
def elsewhere(tmp_path, monkeypatch):
    """CWD with no assets; the env var starts unset."""
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.delenv(ASSET_ROOT_ENV, raising=False)
    return cwd


def test_default_is_cwd(elsewhere):
    assert asset_root() == Path.cwd()
    assert locate_asset(REL) is None


def test_env_resolves_without_chdir(elsewhere, tmp_path, monkeypatch):
    root = tmp_path / "pack-root"
    f = _tree(root)
    monkeypatch.setenv(ASSET_ROOT_ENV, str(root))
    assert asset_root() == root
    assert locate_asset(REL) == f
    assert Path.cwd() == elsewhere


def test_explicit_root_beats_env_and_env_beats_cwd(elsewhere, tmp_path, monkeypatch):
    env_root = tmp_path / "env-root"
    explicit = tmp_path / "explicit-root"
    _tree(env_root)
    _tree(elsewhere)
    monkeypatch.setenv(ASSET_ROOT_ENV, str(env_root))
    assert locate_asset(REL, explicit) is None  # explicit wins even when empty
    assert locate_asset(REL) == env_root / REL  # env wins over cwd


def test_empty_env_falls_back_to_cwd(elsewhere, monkeypatch):
    monkeypatch.setenv(ASSET_ROOT_ENV, "")
    assert asset_root() == Path.cwd()


def test_env_is_read_per_call_not_cached(elsewhere, tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    _tree(a)
    _tree(b)
    monkeypatch.setenv(ASSET_ROOT_ENV, str(a))
    assert locate_asset(REL) == a / REL
    monkeypatch.setenv(ASSET_ROOT_ENV, str(b))
    assert locate_asset(REL) == b / REL


def test_diagram_layout_embeds_from_env_root(elsewhere, tmp_path, monkeypatch):
    root = tmp_path / "pack-root"
    _tree(root)
    monkeypatch.setenv(ASSET_ROOT_ENV, str(root))
    value, ref = diagram_layout._embed_asset_image(REL)
    assert value.startswith("data:image/svg+xml,") and ref == REL


def test_export_raster_asset_root_is_lazy(elsewhere, tmp_path, monkeypatch):
    assert export_raster.ASSET_ROOT == Path.cwd()
    root = tmp_path / "pack-root"
    monkeypatch.setenv(ASSET_ROOT_ENV, str(root))
    assert export_raster.ASSET_ROOT == root
    with pytest.raises(AttributeError):
        export_raster.NOT_A_NAME  # noqa: B018


def test_export_raster_helpers_use_env_and_repo_root_still_wins(elsewhere, tmp_path, monkeypatch):
    root = tmp_path / "pack-root"
    _tree(root)
    text = f'<mxCell style="image;image={REL};"/>'
    assert export_raster.missing_assets(text) == [REL]
    monkeypatch.setenv(ASSET_ROOT_ENV, str(root))
    assert export_raster.missing_assets(text) == []
    assert "image=data:image/svg+xml," in export_raster.inline_local_images(text)
    # an explicit repo_root (``--repo-root``) beats the env var
    assert export_raster.missing_assets(text, tmp_path / "empty") == [REL]
