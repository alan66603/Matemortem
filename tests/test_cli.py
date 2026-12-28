import pytest

from matemortem.cli import main
from tests.conftest import FIXTURES


def test_no_engine_reports_mate_in_one(capsys):
    assert main(["analyze", str(FIXTURES / "game3.pgn"), "--color", "white", "--no-engine"]) == 0
    out = capsys.readouterr().out
    assert "52. Bd4+" in out and "missed mate in 1: Qc7#" in out
    assert "4 mistake(s)" in out


def test_black_moves_use_ellipsis(capsys):
    main(["analyze", str(FIXTURES / "game2.pgn"), "--color", "b", "--no-engine"])
    assert "17... Be2" in capsys.readouterr().out


def test_player_name_picks_the_color(capsys):
    main(["analyze", str(FIXTURES / "game2.pgn"), "--player", "me", "--no-engine"])
    assert "Analyzing as Black" in capsys.readouterr().out


def test_unknown_player_is_an_error():
    with pytest.raises(SystemExit, match="neither White nor Black"):
        main(["analyze", str(FIXTURES / "game2.pgn"), "--player", "nobody", "--no-engine"])


def test_missing_stockfish_suggests_no_engine(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("STOCKFISH_PATH", str(tmp_path / "missing"))
    assert main(["analyze", str(FIXTURES / "game3.pgn"), "--color", "white"]) == 2
    assert "--no-engine" in capsys.readouterr().err


def test_missing_file_is_a_clean_error(tmp_path):
    with pytest.raises(SystemExit, match="file not found"):
        main(["analyze", str(tmp_path / "nope.pgn"), "--color", "white", "--no-engine"])


def test_directory_is_a_clean_error(tmp_path):
    with pytest.raises(SystemExit, match="could not read"):
        main(["analyze", str(tmp_path), "--color", "white", "--no-engine"])
