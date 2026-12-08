"""1.19.0 (FB-11): ``rule-engine-check-rasters`` accepts a folder positionally,
either ``.drawio`` or ``.drawio.png`` in ``--file``, and says what ``--file``
expects when given something else."""

from __future__ import annotations

from pathlib import Path

from test_raster_gate import _png_bytes, _write_bytes, _write_text

from rule_engine.raster_gate import main


def _tree(tmp_path: Path) -> Path:
    """A repo with one good diagram and one over-budget (failing) diagram."""
    good = tmp_path / "d" / "good.drawio"
    bad = tmp_path / "d" / "bad.drawio"
    _write_text(str(good), "<mxfile/>")
    _write_text(str(bad), "<mxfile/>")
    # width 3485 fails the budget; the good one is missing a png -> use allow-missing
    _write_bytes(str(bad) + ".png", _png_bytes(3485))
    return tmp_path


def test_folder_positional_scans_that_folder(tmp_path, capsys):
    repo = _tree(tmp_path)
    assert main([str(repo / "d"), "--repo-root", str(repo), "--allow-missing"]) == 1
    assert "bad.drawio.png" in capsys.readouterr().err


def test_folder_positional_matches_examples_flag(tmp_path):
    repo = _tree(tmp_path)
    by_flag = main(["--examples", str(repo / "d"), "--repo-root", str(repo), "--allow-missing"])
    by_pos = main([str(repo / "d"), "--repo-root", str(repo), "--allow-missing"])
    assert by_flag == by_pos == 1


def test_file_accepts_drawio_path(tmp_path):
    repo = _tree(tmp_path)
    rc = main(
        ["--file", str(repo / "d" / "good.drawio"), "--repo-root", str(repo), "--allow-missing"]
    )
    assert rc == 0  # the failing sibling is out of scope


def test_file_accepts_png_path_as_the_same_diagram(tmp_path):
    repo = _tree(tmp_path)
    assert main(["--file", str(repo / "d" / "bad.drawio.png"), "--repo-root", str(repo)]) == 1
    assert (
        main(
            [
                "--file",
                str(repo / "d" / "good.drawio.png"),
                "--repo-root",
                str(repo),
                "--allow-missing",
            ]
        )
        == 0
    )


def test_file_rejects_other_names_with_a_clear_message(tmp_path, capsys):
    repo = _tree(tmp_path)
    rc = main(["--file", str(repo / "d" / "notes.txt"), "--repo-root", str(repo)])
    err = capsys.readouterr().err
    assert rc == 2
    assert "--file expects a .drawio source or its exported .drawio.png" in err
