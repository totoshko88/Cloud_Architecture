"""FB-FDE-2: the exporter corrects a PNG that renders taller than its budget."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

from rule_engine import export_raster as er

_DRAWIO = """<mxfile><diagram id="d" name="p"><mxGraphModel><root>
<mxCell id="0"/><mxCell id="1" parent="0"/>
<mxCell id="a" value="" style="rounded=0;" vertex="1" parent="1">
<mxGeometry x="0" y="0" width="400" height="{h}" as="geometry"/></mxCell>
</root></mxGraphModel></diagram></mxfile>
"""


def _png(w: int, h: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00"))
        + chunk(b"IEND", b"")
    )


def _fake_drawio(extra_model_px: int, calls: list[float]):
    """A draw.io stand-in: the real crop is ``extra_model_px`` taller than the
    model height the estimate saw."""

    def run(cmd, check, timeout):
        scale = float(cmd[cmd.index("--scale") + 1])
        src = Path(cmd[-1])
        h = int(src.read_text().split('height="')[1].split('"')[0])
        calls.append(scale)
        w = int(400 * scale) + 16
        Path(cmd[cmd.index("--output") + 1]).write_bytes(
            _png(w, int((h + extra_model_px) * scale) + 16)
        )

    return run


def _export(tmp_path, monkeypatch, h, extra):
    src = tmp_path / "t.drawio"
    src.write_text(_DRAWIO.format(h=h))
    calls: list[float] = []
    monkeypatch.setattr(er.subprocess, "run", _fake_drawio(extra, calls))
    out = er.export_one(src, repo_root=tmp_path)
    return out, calls


def test_over_budget_height_is_re_exported_once(tmp_path, monkeypatch):
    out, calls = _export(tmp_path, monkeypatch, 2830, 13)
    assert len(calls) == 2  # first render overshoots, the correction fixes it
    assert er._png_height(out) <= er.FLOW_MAX_HEIGHT
    assert calls[1] < calls[0]


def test_within_budget_height_exports_once(tmp_path, monkeypatch):
    out, calls = _export(tmp_path, monkeypatch, 400, 13)
    assert len(calls) == 1
    assert er._png_height(out) <= er.FLOW_MAX_HEIGHT


def test_height_budget_is_class_aware():
    assert er._height_budget("landscape") == er.LANDSCAPE_MAX_HEIGHT
    assert er._height_budget("flow") == er.FLOW_MAX_HEIGHT
    assert er._height_budget("slide") == 1000


def test_png_height_of_unreadable_file_is_zero(tmp_path):
    assert er._png_height(tmp_path / "missing.png") == 0


# --- 1.21.0 (FB-HM7-2): a scale rounded UP to 3 dp left a 3601 px render ---------------


def test_exporter_and_gate_share_the_landscape_height_budget():
    from rule_engine import raster_gate as rg

    assert rg.LANDSCAPE_MAX_HEIGHT_PX == er.LANDSCAPE_MAX_HEIGHT == 3600
    assert er._height_budget("landscape") == rg.LANDSCAPE_MAX_HEIGHT_PX


def test_correction_floors_to_three_decimals(tmp_path):
    calls: list[float] = []
    png = tmp_path / "o.png"
    png.write_bytes(_png(600, 3612))

    def run_export(s: float) -> None:
        calls.append(s)
        png.write_bytes(_png(600, 3590))

    out = er._correct_height_overshoot(png, 1.5, "landscape", run_export)
    assert calls == [1.494] and out == 1.494  # 1.5 * 3599 / 3612 = 1.49459 -> floor, not 1.495


def test_correction_re_measures_until_the_png_is_within_budget(tmp_path):
    calls: list[float] = []
    png = tmp_path / "o.png"
    png.write_bytes(_png(600, 3612))

    def run_export(s: float) -> None:
        calls.append(s)
        png.write_bytes(_png(600, 3601 if len(calls) == 1 else 3598))

    out = er._correct_height_overshoot(png, 1.5, "landscape", run_export)
    assert len(calls) == 2 and calls[1] < calls[0] < 1.5
    assert er._png_height(png) <= er.LANDSCAPE_MAX_HEIGHT and out == calls[1]
