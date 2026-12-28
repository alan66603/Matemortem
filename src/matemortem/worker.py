"""Analyze queued games, saving each move as soon as it is evaluated.

Pending games are claimed one at a time and share a single engine process.
A game interrupted by a stop request or a crash goes back to the queue and
is analyzed from the start next time.
"""

from __future__ import annotations

import io
import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import chess.engine
import chess.pgn

from matemortem import db
from matemortem.analysis import DEFAULT_LIMIT, DEFAULT_THRESHOLDS, Thresholds, iter_analysis
from matemortem.engine import open_engine


@dataclass
class WorkerReport:
    done: list[int] = field(default_factory=list)
    failed: dict[int, str] = field(default_factory=dict)
    stopped: bool = False


class Stopped(Exception):
    pass


class WorkerBusyError(RuntimeError):
    """Another worker (CLI or GUI) is already analyzing this database."""


class WorkerLock:
    """An OS file lock next to the database: one worker per database.

    The lock is released by the OS if the process dies, so a crash never
    leaves it stuck. While it is held, games marked running really are
    being analyzed, so only the holder may reset them.
    """

    def __init__(self, db_path: str | os.PathLike[str] | None) -> None:
        base = Path(db_path) if db_path is not None else db.default_path()
        self.path = base.with_name(base.name + ".worker.lock")
        self._file = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+b")  # noqa: SIM115 - held until release()
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise WorkerBusyError("another Matemortem worker is analyzing this database") from None
        self._file = f

    def release(self) -> None:
        if self._file is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        finally:
            self._file.close()
            self._file = None

    def __enter__(self) -> WorkerLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def engine_name(engine: chess.engine.SimpleEngine | None) -> str | None:
    return engine.id.get("name") if engine is not None else None


def analyze_stored_game(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    engine: chess.engine.SimpleEngine | None,
    *,
    limit: chess.engine.Limit = DEFAULT_LIMIT,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
    stop: threading.Event | None = None,
    on_move: Callable[[int, int], None] | None = None,
) -> None:
    """Analyze one claimed game. Raises Stopped if `stop` is set midway."""
    game = chess.pgn.read_game(io.StringIO(row["pgn"]))
    if game is None:
        raise ValueError("stored PGN could not be parsed")
    if game.errors:
        raise ValueError(f"stored PGN has errors: {game.errors[0]}")
    color = db.parse_color(row["user_color"])
    db.start_analysis(conn, row["id"])
    for m in iter_analysis(game, color, engine, limit=limit, thresholds=thresholds):
        db.save_move(conn, row["id"], m)
        if on_move is not None:
            on_move(row["id"], m.ply)
        if stop is not None and stop.is_set():
            raise Stopped
    db.finish_analysis(conn, row["id"], engine=engine_name(engine), depth=limit.depth)


def run_worker(
    conn: sqlite3.Connection,
    engine: chess.engine.SimpleEngine | None,
    *,
    limit: chess.engine.Limit = DEFAULT_LIMIT,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
    stop: threading.Event | None = None,
    on_game: Callable[[sqlite3.Row], None] | None = None,
    on_move: Callable[[int, int], None] | None = None,
) -> WorkerReport:
    """Analyze pending games until the queue is empty or `stop` is set."""
    report = WorkerReport()
    db.reset_running(conn)
    while not (stop is not None and stop.is_set()):
        row = db.next_pending(conn)
        if row is None:
            break
        if on_game is not None:
            on_game(row)
        try:
            analyze_stored_game(
                conn, row, engine, limit=limit, thresholds=thresholds, stop=stop, on_move=on_move
            )
        except Stopped:
            db.requeue(conn, [row["id"]])
            report.stopped = True
            break
        except chess.engine.EngineError:
            # Not the game's fault: put it back and stop, the engine is gone.
            db.requeue(conn, [row["id"]])
            raise
        except Exception as exc:  # noqa: BLE001 - record any per-game failure
            db.fail_analysis(conn, row["id"], f"{type(exc).__name__}: {exc}")
            report.failed[row["id"]] = str(exc)
        else:
            report.done.append(row["id"])
    if stop is not None and stop.is_set():
        report.stopped = True
    return report


@dataclass(frozen=True)
class Progress:
    game_id: int
    ply: int  # last ply saved, -1 before the first
    total_plies: int


class BackgroundWorker:
    """Runs `run_worker` in a thread with its own database connection and engine.

    Call `start()` whenever games are queued: it wakes a running worker, or
    starts a new thread if the last one finished.
    """

    def __init__(
        self,
        db_path: str | os.PathLike[str] | None = None,
        *,
        stockfish: str | os.PathLike[str] | None = None,
        use_engine: bool = True,
        limit: chess.engine.Limit = DEFAULT_LIMIT,
        thresholds: Thresholds = DEFAULT_THRESHOLDS,
    ) -> None:
        self._db_path = db_path
        self.stockfish = stockfish
        self._use_engine = use_engine
        self._limit = limit
        self._thresholds = thresholds
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._exiting = False
        self._thread: threading.Thread | None = None
        self.report = WorkerReport()
        self.error: BaseException | None = None
        self.engine_name: str | None = None
        self.progress: Progress | None = None

    def start(self) -> None:
        with self._lock:
            self._wake.set()
            if self._thread is not None and self._thread.is_alive() and not self._exiting:
                return
            self._stop.clear()
            self._exiting = False
            self.error = None
            self._thread = threading.Thread(target=self._run, name="matemortem-worker", daemon=True)
            self._thread.start()

    def stop(self, timeout: float | None = None) -> None:
        self._stop.set()
        self.join(timeout)

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._exiting

    def _on_game(self, row: sqlite3.Row) -> None:
        game = chess.pgn.read_game(io.StringIO(row["pgn"]))
        total = sum(1 for _ in game.mainline_moves()) if game is not None else 0
        self.progress = Progress(row["id"], -1, total)

    def _on_move(self, game_id: int, ply: int) -> None:
        if self.progress is not None:
            self.progress = Progress(game_id, ply, self.progress.total_plies)

    def _run(self) -> None:
        conn = db.connect(self._db_path)
        engine = None
        lock = WorkerLock(self._db_path)
        try:
            lock.acquire()
            if self._use_engine:
                engine = open_engine(self.stockfish)
                self.engine_name = engine_name(engine)
            while True:
                self._wake.clear()
                report = run_worker(
                    conn,
                    engine,
                    limit=self._limit,
                    thresholds=self._thresholds,
                    stop=self._stop,
                    on_game=self._on_game,
                    on_move=self._on_move,
                )
                self.report.done.extend(report.done)
                self.report.failed.update(report.failed)
                self.progress = None
                with self._lock:
                    # Games queued after the last empty check set _wake.
                    if self._stop.is_set() or not self._wake.is_set():
                        self.report.stopped = self._stop.is_set()
                        self._exiting = True
                        break
        except BaseException as exc:  # noqa: BLE001 - surfaced through .error
            self.error = exc
            with self._lock:
                self._exiting = True
        finally:
            self.progress = None
            if engine is not None:
                engine.quit()
            lock.release()
            conn.close()
