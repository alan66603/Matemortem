import sqlite3

import chess
import pytest

from matemortem import db
from matemortem.analysis import analyze_game
from matemortem.engine import Evaluation
from matemortem.importer import parse_pgn_text
from tests.conftest import FIXTURES, load_game


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    yield c
    c.close()


def _fixture_game(name="game3", color=chess.WHITE):
    text = (FIXTURES / f"{name}.pgn").read_text(encoding="utf-8")
    (parsed,) = parse_pgn_text(text, color=color)
    return parsed.game


def test_new_database_is_at_latest_version(conn):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_reopening_does_not_rerun_migrations(tmp_path):
    db.connect(tmp_path / "a.db").close()
    c = db.connect(tmp_path / "a.db")
    assert c.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)


def test_newer_schema_is_refused(tmp_path):
    raw = sqlite3.connect(tmp_path / "new.db")
    raw.execute(f"PRAGMA user_version = {len(db.MIGRATIONS) + 1}")
    raw.close()
    with pytest.raises(RuntimeError, match="newer"):
        db.connect(tmp_path / "new.db")


def test_default_path_honours_env(monkeypatch, tmp_path):
    monkeypatch.setenv(db.ENV_VAR, str(tmp_path / "x.db"))
    assert db.default_path() == tmp_path / "x.db"


def test_settings_round_trip(conn):
    assert db.get_setting(conn, "username") is None
    db.set_setting(conn, "username", "me")
    db.set_setting(conn, "username", "me2")
    assert db.get_setting(conn, "username") == "me2"


def test_duplicate_game_is_skipped(conn):
    game = _fixture_game()
    first = db.insert_game(conn, game)
    assert first is not None
    assert db.insert_game(conn, game) is None
    assert len(db.list_games(conn)) == 1
    assert db.get_game(conn, first)["status"] == "pending"


def test_queue_claims_each_game_once(conn):
    a = db.insert_game(conn, _fixture_game("game1", chess.BLACK))
    b = db.insert_game(conn, _fixture_game("game2", chess.BLACK))
    claimed = {db.next_pending(conn)["id"], db.next_pending(conn)["id"]}
    assert claimed == {a, b}
    assert db.next_pending(conn) is None
    assert db.reset_running(conn) == 2
    assert db.next_pending(conn) is not None


def test_failed_games_can_be_requeued(conn):
    gid = db.insert_game(conn, _fixture_game())
    db.next_pending(conn)
    db.fail_analysis(conn, gid, "boom")
    assert db.get_game(conn, gid)["error"] == "boom"
    assert db.requeue(conn) == 1
    assert db.get_game(conn, gid)["status"] == "pending"


def test_moves_round_trip(conn):
    gid = db.insert_game(conn, _fixture_game())
    result = analyze_game(load_game("game3"), chess.WHITE, engine=None)
    db.start_analysis(conn, gid)
    for m in result.moves:
        db.save_move(conn, gid, m)
    db.finish_analysis(conn, gid, engine=None, depth=None)

    rows = db.get_moves(conn, gid)
    assert len(rows) == len(result.moves)
    r52 = next(r for r in rows if r["move_number"] == 52 and r["color"] == "white")
    assert (r52["san"], r52["category"], r52["mating_moves"]) == (
        "Bd4+",
        "missed_mate_in_1",
        "Qc7#",
    )
    # game3 ends by resignation: no terminal evaluation without an engine.
    assert rows[-1]["eval_after"] is None
    assert db.list_games(conn)[0]["mistakes"] == 4
    assert db.get_game(conn, gid)["status"] == "done"


def test_terminal_evaluation_is_stored(conn):
    gid = db.insert_game(conn, _fixture_game("game2", chess.BLACK))
    result = analyze_game(load_game("game2"), chess.BLACK, engine=None)
    for m in result.moves:
        db.save_move(conn, gid, m)
    last = db.get_moves(conn, gid)[-1]
    assert last["san"] == "Qf7#"
    assert Evaluation.from_text(last["eval_after"]).win_percent(chess.WHITE) == 100.0


def test_reanalysis_clears_old_moves(conn):
    gid = db.insert_game(conn, _fixture_game())
    result = analyze_game(load_game("game3"), chess.WHITE, engine=None)
    db.save_move(conn, gid, result.moves[0])
    db.start_analysis(conn, gid)
    assert db.get_moves(conn, gid) == []


def test_deleting_a_game_removes_its_moves(conn):
    gid = db.insert_game(conn, _fixture_game())
    result = analyze_game(load_game("game3"), chess.WHITE, engine=None)
    db.save_move(conn, gid, result.moves[0])
    with conn:
        conn.execute("DELETE FROM games WHERE id = ?", (gid,))
    assert conn.execute("SELECT count(*) FROM moves").fetchone()[0] == 0


def test_fetch_state_round_trip(conn):
    url = "https://api.chess.com/pub/player/me/games/2026/11"
    assert db.get_fetch_state(conn, "me", url) is None
    db.set_fetch_state(conn, "me", url, etag='W/"a"', last_modified=None)
    db.set_fetch_state(conn, "me", url, etag='W/"b"', last_modified="x")
    row = db.get_fetch_state(conn, "me", url)
    assert (row["etag"], row["last_modified"]) == ('W/"b"', "x")
    assert db.fetched_archives(conn, "me") == {url}
