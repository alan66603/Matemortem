import threading

import chess
import chess.engine
import pytest

from matemortem import db
from matemortem.importer import parse_pgn_text
from matemortem.worker import BackgroundWorker, run_worker
from tests.conftest import FIXTURES, USER_COLOR


def _add(conn, name):
    text = (FIXTURES / f"{name}.pgn").read_text()
    (parsed,) = parse_pgn_text(text, color=USER_COLOR[name])
    return db.insert_game(conn, parsed.game)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "w.db")
    yield c
    c.close()


def test_worker_drains_the_queue_without_engine(conn):
    ids = [_add(conn, n) for n in ("game1", "game2", "game3")]
    report = run_worker(conn, None)
    assert sorted(report.done) == sorted(ids)
    games = {g["id"]: g for g in db.list_games(conn)}
    assert all(g["status"] == "done" for g in games.values())
    assert [games[i]["mistakes"] for i in ids] == [0, 1, 4]


def test_moves_are_saved_while_analyzing(conn):
    gid = _add(conn, "game3")
    seen = []
    run_worker(conn, None, on_move=lambda g, p: seen.append(len(db.get_moves(conn, g))))
    assert seen[:3] == [1, 2, 3]
    assert len(db.get_moves(conn, gid)) == seen[-1]


def test_stop_requeues_the_current_game(conn):
    gid = _add(conn, "game3")
    stop = threading.Event()

    def on_move(game_id, ply):
        if ply == 10:
            stop.set()

    report = run_worker(conn, None, stop=stop, on_move=on_move)
    assert report.stopped and report.done == []
    assert db.get_game(conn, gid)["status"] == "pending"


def test_interrupted_running_game_is_resumed(conn):
    gid = _add(conn, "game2")
    db.next_pending(conn)  # simulate a crash after claiming
    assert db.get_game(conn, gid)["status"] == "running"
    report = run_worker(conn, None)
    assert report.done == [gid]


def test_bad_game_is_marked_failed_and_others_continue(conn):
    bad = _add(conn, "game1")
    good = _add(conn, "game2")
    with conn:
        conn.execute("UPDATE games SET pgn = '1. e4 e5 2. Ke3' WHERE id = ?", (bad,))
    report = run_worker(conn, None)
    assert report.done == [good]
    assert bad in report.failed
    assert db.get_game(conn, bad)["status"] == "failed"


def test_background_worker_uses_its_own_connection(tmp_path):
    path = tmp_path / "bg.db"
    conn = db.connect(path)
    gid = _add(conn, "game2")
    worker = BackgroundWorker(path, use_engine=False)
    worker.start()
    worker.join(timeout=30)
    assert not worker.running and worker.error is None
    assert worker.report.done == [gid]
    assert db.get_game(conn, gid)["status"] == "done"


def test_background_worker_reports_missing_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCKFISH_PATH", str(tmp_path / "missing"))
    worker = BackgroundWorker(tmp_path / "bg.db")
    worker.start()
    worker.join(timeout=30)
    assert "Stockfish not found" in str(worker.error)


@pytest.mark.engine
def test_worker_with_engine_stores_classified_moves(engine, conn):
    gid = _add(conn, "game2")
    run_worker(conn, engine, limit=chess.engine.Limit(depth=12))
    game = db.get_game(conn, gid)
    assert game["status"] == "done"
    assert game["engine"].startswith("Stockfish") and game["depth"] == 12
    by_move = {(r["move_number"], r["color"]): r for r in db.get_moves(conn, gid)}
    assert by_move[(17, "black")]["category"] == "allowed_mate_in_1"
    assert by_move[(16, "black")]["category"] in {"hung_material", "missed_tactic"}
    assert by_move[(16, "black")]["best_pv"].startswith("Bxh2+")
    assert all(r["eval_before"] for r in by_move.values())


def test_background_worker_restarts_for_new_games(tmp_path):
    path = tmp_path / "bg.db"
    conn = db.connect(path)
    worker = BackgroundWorker(path, use_engine=False)
    worker.start()
    worker.join(timeout=30)
    assert worker.report.done == []

    gid = _add(conn, "game1")
    worker.start()
    worker.join(timeout=30)
    assert worker.report.done == [gid]
    assert worker.progress is None and not worker.running


def test_only_one_worker_per_database(tmp_path):
    from matemortem.worker import WorkerBusyError, WorkerLock

    path = tmp_path / "lock.db"
    with WorkerLock(path):
        with pytest.raises(WorkerBusyError):
            WorkerLock(path).acquire()
        worker = BackgroundWorker(path, use_engine=False)
        worker.start()
        worker.join(timeout=30)
        assert isinstance(worker.error, WorkerBusyError)
    # Released: a new worker can run.
    with WorkerLock(path):
        pass


def test_cli_worker_refuses_while_locked(tmp_path):
    from matemortem.cli import main
    from matemortem.worker import WorkerLock

    path = tmp_path / "lock.db"
    with WorkerLock(path), pytest.raises(SystemExit, match="another worker"):
        main(["--db", str(path), "worker", "--no-engine"])
