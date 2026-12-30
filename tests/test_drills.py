import sqlite3
from datetime import UTC, datetime, timedelta

import chess
import pytest

from matemortem import db, drills
from matemortem.analysis import analyze_game
from matemortem.drills import EngineRequired, judge, next_schedule
from matemortem.importer import parse_pgn_text
from matemortem.models import Category
from tests.conftest import FIXTURES, USER_COLOR, load_game

# Drills are made "now", so the tests must not run on a fixed date.
NOW = datetime.now(UTC).replace(microsecond=0)  # stored times have whole seconds


def _position(name, number, color):
    """FEN before the user's move `number` in a fixture game."""
    board = load_game(name).board()
    for move in load_game(name).mainline_moves():
        if board.fullmove_number == number and board.turn == color:
            return board.fen()
        board.push(move)
    raise AssertionError("move not found")


G3_52 = _position("game3", 52, chess.WHITE)  # Qc7# was missed (Bd4+ played)
G2_17 = _position("game2", 17, chess.BLACK)  # Be2 allowed Qf7#
G3_15 = _position("game3", 15, chess.WHITE)  # f3 left the c6 knight hanging
G3_72 = _position("game3", 72, chess.WHITE)  # Qb2+ gave the queen away with mate on


def _mv(fen, san):
    return chess.Board(fen).parse_san(san)


# --- judging without an engine ------------------------------------------------


def test_missed_mate_needs_a_mate():
    assert judge(G3_52, Category.MISSED_MATE_IN_1, _mv(G3_52, "Qc7#"), None).correct
    v = judge(G3_52, Category.MISSED_MATE_IN_1, _mv(G3_52, "Bd4+"), None)
    assert not v.correct and v.solutions == ["Qc7#"] and v.answer_san == "Bd4+"


def test_any_mate_solves_a_missed_mate():
    fen = "6k1/5ppp/8/8/8/8/8/RR4K1 w - - 0 1"
    for san in ("Ra8#", "Rb8#"):
        assert judge(fen, Category.MISSED_MATE_IN_1, _mv(fen, san), None).correct


def test_allowed_mate_answer_must_stop_the_mate():
    v = judge(G2_17, Category.ALLOWED_MATE_IN_1, _mv(G2_17, "Be2"), None)
    assert not v.correct and v.refutation == ["Qf7#"]
    assert judge(G2_17, Category.ALLOWED_MATE_IN_1, _mv(G2_17, "Qe7"), None).correct


def test_engine_drills_need_an_engine():
    with pytest.raises(EngineRequired):
        judge(G3_15, Category.HUNG_MATERIAL, _mv(G3_15, "Nb4"), None)


def test_illegal_answer_is_rejected():
    with pytest.raises(ValueError):
        judge(G3_52, Category.MISSED_MATE_IN_1, chess.Move.from_uci("a1a8"), None)


# --- judging with an engine ------------------------------------------------------


@pytest.mark.engine
def test_wrong_mate_answer_shows_the_reply(engine):
    v = judge(G3_52, Category.MISSED_MATE_IN_1, _mv(G3_52, "Bd4+"), engine)
    # The king walks out of the check; which square depends on the engine.
    assert not v.correct and v.refutation and v.refutation[0].startswith("K")


@pytest.mark.engine
def test_best_move_solves_an_engine_drill(engine):
    v = judge(G3_15, Category.HUNG_MATERIAL, _mv(G3_15, "Nb4"), engine)
    assert v.correct and v.refutation == []


@pytest.mark.engine
def test_repeating_the_mistake_is_wrong_and_refuted(engine):
    v = judge(G3_15, Category.HUNG_MATERIAL, _mv(G3_15, "f3"), engine)
    assert not v.correct
    assert v.refutation[0] == "Qxc6"
    assert v.solutions == ["Nb4"]


@pytest.mark.engine
def test_forced_mate_must_stay_fast(engine):
    # Qb2+ still mates eventually, but only after giving the queen away.
    v = judge(G3_72, Category.HUNG_MATERIAL, _mv(G3_72, "Qb2+"), engine)
    assert not v.correct
    assert v.best_eval.mate(chess.WHITE) is not None
    assert v.answer_eval.mate(chess.WHITE) > v.best_eval.mate(chess.WHITE) + 2


@pytest.mark.engine
def test_any_equally_fast_mate_is_accepted(engine):
    # Two different back-rank mates; the engine prefers one, both must pass.
    fen = "6k1/5ppp/8/8/8/8/5PPP/1R2R1K1 w - - 0 1"
    for san in ("Re8#", "Rb8#"):
        v = judge(fen, Category.MISSED_SHORT_MATE, _mv(fen, san), engine)
        assert v.correct, (san, v)


# --- scheduling ---------------------------------------------------------------------


def test_schedule_climbs_boxes_and_resets_on_error():
    assert next_schedule(0, True, NOW) == (1, (NOW + timedelta(days=1)).isoformat())
    assert next_schedule(1, True, NOW)[0] == 2
    assert next_schedule(4, True, NOW) == (5, (NOW + timedelta(days=30)).isoformat())
    assert next_schedule(5, True, NOW)[0] == 5
    box, due = next_schedule(3, False, NOW)
    assert box == 0 and due == (NOW + timedelta(minutes=10)).isoformat()


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "d.db")
    for name in ("game2", "game3"):
        (parsed,) = parse_pgn_text((FIXTURES / f"{name}.pgn").read_text(), color=USER_COLOR[name])
        gid = db.insert_game(c, parsed.game)
        for m in analyze_game(load_game(name), USER_COLOR[name], engine=None).moves:
            db.save_move(c, gid, m)
        db.finish_analysis(c, gid, engine=None, depth=None)
    yield c
    c.close()


def test_finished_analysis_creates_drills(conn):
    rows = conn.execute("SELECT category, count(*) FROM drills GROUP BY category").fetchall()
    assert dict(map(tuple, rows)) == {"missed_mate_in_1": 4, "allowed_mate_in_1": 1}
    assert drills.summary(conn)["due"] == 5


def test_reanalysis_keeps_progress_and_drops_stale_drills(conn):
    drill = conn.execute("SELECT * FROM drills WHERE category = 'allowed_mate_in_1'").fetchone()
    drills.record_attempt(conn, drill, "e8d7", True, scheduled=True, now=NOW)
    gid = drill["game_id"]
    db.finish_analysis(conn, gid, engine=None, depth=None)  # same mistakes
    assert drills.get_drill(conn, drill["id"])["box"] == 1
    with conn:
        conn.execute("UPDATE moves SET category = NULL WHERE game_id = ?", (gid,))
    db.finish_analysis(conn, gid, engine=None, depth=None)
    assert drills.get_drill(conn, drill["id"]) is None


def test_next_due_puts_mate_in_one_first(conn):
    with conn:
        conn.execute("UPDATE drills SET category = 'hung_material' WHERE id = 1")
    # The fixture's drills fall due when they are made, at the real clock.
    later = datetime.now(UTC) + timedelta(seconds=1)
    first = drills.next_due(conn, now=later)
    assert first["category"] in ("missed_mate_in_1", "allowed_mate_in_1")
    hung = drills.next_due(conn, categories=["hung_material"], now=later)
    assert hung["id"] == 1


def test_answered_drill_is_not_due_until_later(conn):
    later = datetime.now(UTC) + timedelta(seconds=1)
    drill = drills.next_due(conn, now=later)
    updated = drills.record_attempt(conn, drill, "a1a2", True, scheduled=True, now=later)
    assert updated["box"] == 1 and updated["attempts"] == 1 and updated["correct"] == 1
    assert drills.next_due(conn, exclude=[], now=later)["id"] != drill["id"]
    assert drills.summary(conn, now=later)["due"] == 4


def test_retries_are_logged_but_do_not_reschedule(conn):
    drill = drills.next_due(conn, now=NOW + timedelta(days=1))
    drills.record_attempt(conn, drill, "a1a2", False, scheduled=True, now=NOW)
    after = drills.record_attempt(
        conn, drills.get_drill(conn, drill["id"]), "b1b2", True, scheduled=False, now=NOW
    )
    assert after["box"] == 0 and after["last_result"] == "wrong" and after["attempts"] == 1
    count = conn.execute("SELECT count(*) FROM drill_attempts").fetchone()[0]
    assert count == 2


def test_context_names_the_original_move(conn):
    drill = conn.execute("SELECT * FROM drills WHERE category = 'allowed_mate_in_1'").fetchone()
    ctx = drills.drill_context(conn, drill)
    assert (ctx["move_number"], ctx["color"], ctx["played_san"]) == (17, "black", "Be2")


def test_migration_backfills_drills_for_analyzed_games(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.executescript(f"BEGIN;{db.MIGRATIONS[0]}PRAGMA user_version = 1;COMMIT;")
    raw.close()
    # Fill it like a version-1 install would.
    c = db.connect(path)  # migrates to the latest version
    with c:
        c.execute("DELETE FROM drills")
        c.execute("PRAGMA user_version = 1")
        c.execute("DROP TABLE drill_attempts")
        c.execute("DROP TABLE drills")
        c.execute("DROP TABLE comments")  # added after version 1 too
    (parsed,) = parse_pgn_text((FIXTURES / "game3.pgn").read_text(), color=chess.WHITE)
    gid = db.insert_game(c, parsed.game)
    for m in analyze_game(load_game("game3"), chess.WHITE, engine=None).moves:
        db.save_move(c, gid, m)
    with c:
        c.execute("UPDATE games SET status = 'done' WHERE id = ?", (gid,))
    c.close()

    c = db.connect(path)
    assert c.execute("SELECT count(*) FROM drills").fetchone()[0] == 4


def test_sync_all_drills_fills_gaps(conn):
    with conn:
        conn.execute("DELETE FROM drills")
    db.sync_all_drills(conn)
    assert conn.execute("SELECT count(*) FROM drills").fetchone()[0] == 5
