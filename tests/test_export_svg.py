"""Opt-in SVG export (``rule-engine-export-raster --format svg``).

Everything except ``test_real_drawio_export_is_byte_stable`` runs without the
draw.io CLI (a stub writes the SVG); the real-CLI test skips when it is absent.
"""

from __future__ import annotations

import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from rule_engine import export_raster as er

_MINI = (
    '<mxfile><diagram id="d" name="d"><mxGraphModel><root>'
    '<mxCell id="0"/><mxCell id="1" parent="0"/>'
    '<mxCell id="a" value="A" style="rounded=1;" vertex="1" parent="1">'
    '<mxGeometry x="40" y="40" width="80" height="40" as="geometry"/></mxCell>'
    '<mxCell id="b" value="B" style="rounded=1;" vertex="1" parent="1">'
    '<mxGeometry x="240" y="40" width="80" height="40" as="geometry"/></mxCell>'
    '<mxCell id="e" value="1" style="endArrow=open;" edge="1" parent="1" source="a" target="b">'
    '<mxGeometry relative="1" as="geometry"/></mxCell>'
    "</root></mxGraphModel></diagram></mxfile>"
)


def _svg(token: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\r\n'
        '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "x">\r\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1px"><style id="{token}">'
        f'.{token} {{}}</style><g class="{token}"/></svg>'
    )


def _stub_drawio(tokens: list[str]):
    """A subprocess.run stand-in that writes an SVG with a fresh random id per call."""

    def run(cmd, check=True, timeout=None):
        assert cmd[cmd.index("--format") + 1] == "svg"
        out = Path(cmd[cmd.index("--output") + 1])
        out.write_text(_svg(tokens.pop(0)), encoding="utf-8")

    return run


def test_normalise_renumbers_random_ids_and_stamps_source():
    out = er.normalise_svg(_svg("ge-svg-AbCdEf123456"), "deadbeef")
    assert "ge-svg-AbCdEf123456" not in out
    assert out.count("ge-svg-1") == 3
    assert "\r" not in out
    assert out.index("source-sha256: deadbeef") < out.index("<svg")
    ET.fromstring(out[out.index("<svg") :])


def test_normalise_is_idempotent_on_stable_input():
    once = er.normalise_svg(_svg("ge-svg-AbCdEf123456"), "abc123")
    assert er.normalise_svg(once, "abc123") == once
    assert once.count("source-sha256") == 1


def test_two_exports_with_different_random_ids_are_identical(tmp_path, monkeypatch):
    src = tmp_path / "x.drawio"
    src.write_text(_MINI, encoding="utf-8")
    monkeypatch.setattr(
        er.subprocess, "run", _stub_drawio(["ge-svg-aaaaaaaaaaaa", "ge-svg-zzzzzzzzzzzz"])
    )
    first = er.export_svg_one(src, tmp_path).read_bytes()
    second = er.export_svg_one(src, tmp_path).read_bytes()
    assert first == second
    assert (tmp_path / "x.drawio.svg").exists()
    assert not (tmp_path / "x.drawio.png").exists()


def test_missing_asset_is_refused(tmp_path):
    src = tmp_path / "x.drawio"
    src.write_text(
        _MINI.replace("rounded=1;", "image=assets/vendor/nope.svg;", 1), encoding="utf-8"
    )
    with pytest.raises(er.MissingAssetError):
        er.export_svg_one(src, tmp_path)


def test_cli_rejects_raster_only_options_with_svg(capsys, tmp_path):
    src = tmp_path / "x.drawio"
    src.write_text(_MINI, encoding="utf-8")
    rc = er.main(["--format", "svg", "--max-width", "900", str(src), "--drawio", "python3"])
    assert rc == 2
    assert "raster options" in capsys.readouterr().err


def test_cli_svg_writes_only_svg(tmp_path, monkeypatch, capsys):
    src = tmp_path / "x.drawio"
    src.write_text(_MINI, encoding="utf-8")
    monkeypatch.setattr(er.subprocess, "run", _stub_drawio(["ge-svg-aaaaaaaaaaaa"]))
    rc = er.main(["--format", "svg", "--repo-root", str(tmp_path), "--drawio", "python3", str(src)])
    assert rc == 0
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("x.")) == [
        "x.drawio",
        "x.drawio.svg",
    ]
    assert "OK:" in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("drawio") is None, reason="draw.io CLI not installed")
def test_real_drawio_export_is_byte_stable(tmp_path):
    src = tmp_path / "x.drawio"
    src.write_text(_MINI, encoding="utf-8")
    try:
        first = er.export_svg_one(src, tmp_path).read_bytes()
        second = er.export_svg_one(src, tmp_path).read_bytes()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        pytest.skip("draw.io CLI cannot run in this environment")
    assert first == second
    assert b"source-sha256:" in first
