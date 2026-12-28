import io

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
    with pytest.raises(SystemExit) as exc:
        main(["analyze", str(FIXTURES / "game3.pgn"), "--color", "white"])
    assert exc.value.code == 2
    assert "--no-engine" in capsys.readouterr().err


def test_missing_file_is_a_clean_error(tmp_path):
    with pytest.raises(SystemExit, match="file not found"):
        main(["analyze", str(tmp_path / "nope.pgn"), "--color", "white", "--no-engine"])


def test_directory_is_a_clean_error(tmp_path):
    with pytest.raises(SystemExit, match="could not read"):
        main(["analyze", str(tmp_path), "--color", "white", "--no-engine"])


@pytest.fixture
def dbfile(tmp_path):
    return str(tmp_path / "cli.db")


def _run(dbfile, *argv):
    return main(["--db", dbfile, *argv])


def test_config_set_and_show(dbfile, capsys):
    _run(dbfile, "config", "set", "username", "Me")
    _run(dbfile, "config", "show")
    out = capsys.readouterr().out
    assert "username  Me" in out and "contact   (not set)" in out


def test_import_worker_show_flow(dbfile, capsys):
    _run(dbfile, "config", "set", "username", "me")
    assert _run(dbfile, "import", str(FIXTURES / "game3.pgn")) == 0
    assert _run(dbfile, "import", str(FIXTURES / "game3.pgn")) == 0
    out = capsys.readouterr().out
    assert "1 new, 0 already stored" in out and "0 new, 1 already stored" in out

    _run(dbfile, "games")
    assert "pending" in capsys.readouterr().out

    assert _run(dbfile, "worker", "--no-engine") == 0
    assert "1 analyzed, 0 failed" in capsys.readouterr().out

    _run(dbfile, "games")
    assert "done" in capsys.readouterr().out

    _run(dbfile, "show", "1")
    out = capsys.readouterr().out
    assert "52. Bd4+" in out and "missed mate in 1: Qc7#" in out and "4 mistake(s)" in out


def test_import_from_stdin_paste(dbfile, capsys, monkeypatch):
    text = "\n\n".join((FIXTURES / f"game{i}.pgn").read_text() for i in (1, 2))
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    assert _run(dbfile, "import", "-", "--player", "me") == 0
    assert "2 new" in capsys.readouterr().out


def test_import_without_known_side_explains(dbfile, capsys):
    assert _run(dbfile, "import", str(FIXTURES / "game1.pgn")) == 1
    assert "--color" in capsys.readouterr().err


def test_fetch_without_username_explains(dbfile):
    with pytest.raises(SystemExit, match="config set username"):
        _run(dbfile, "fetch")


def test_show_unknown_game(dbfile):
    with pytest.raises(SystemExit, match="no game with id 9"):
        _run(dbfile, "show", "9")


def test_reanalyze_requeues(dbfile, capsys):
    _run(dbfile, "import", str(FIXTURES / "game2.pgn"), "--color", "black")
    _run(dbfile, "worker", "--no-engine")
    assert _run(dbfile, "worker", "--no-engine", "--reanalyze", "1") == 0
    assert "1 analyzed" in capsys.readouterr().out.splitlines()[-1]


def test_serve_uses_the_port_setting(dbfile, monkeypatch):
    import uvicorn

    seen = {}
    monkeypatch.setattr("matemortem.cli._port_free", lambda port: True)
    monkeypatch.setattr(uvicorn, "run", lambda app, host, port, log_level: seen.update(port=port))
    _run(dbfile, "serve", "--no-browser", "--no-engine")
    assert seen["port"] == 8631
    _run(dbfile, "config", "set", "port", "8642")
    _run(dbfile, "serve", "--no-browser", "--no-engine")
    assert seen["port"] == 8642
    _run(dbfile, "serve", "--no-browser", "--no-engine", "--port", "8643")
    assert seen["port"] == 8643


def test_serve_reports_a_busy_port(dbfile, monkeypatch):
    monkeypatch.setattr("matemortem.cli._port_free", lambda port: False)
    with pytest.raises(SystemExit, match="port 8631 is in use"):
        _run(dbfile, "serve", "--no-browser", "--no-engine")
