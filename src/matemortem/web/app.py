"""Local web server for the GUI.

Only meant for the user's own machine: it binds to 127.0.0.1 and rejects
requests whose Host or Origin is not local (DNS rebinding), and every /api
request must carry the per-run token embedded in the page, so other
websites cannot drive it from the user's browser.
"""

from __future__ import annotations

import os
import secrets
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, TypeVar
from urllib.parse import urlsplit

import chess
import chess.engine
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from matemortem import __version__, db, drills, play
from matemortem.analysis import Thresholds, grade_move
from matemortem.chesscom import ChessComClient, ChessComError
from matemortem.engine import EngineService, Evaluation, StockfishNotFoundError
from matemortem.fetcher import FetchReport, fetch_games
from matemortem.importer import GameImportError, free_board_game, parse_pgn_text
from matemortem.mate import mating_moves as mate_moves
from matemortem.models import Category
from matemortem.worker import BackgroundWorker

STATIC = Path(__file__).parent / "static"
TOKEN_HEADER = "X-Matemortem-Token"
TOKEN_PLACEHOLDER = "__MATEMORTEM_TOKEN__"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
SETTING_KEYS = ("username", "contact", "stockfish", "language")
T = TypeVar("T")


@dataclass
class FetchJob:
    running: bool = False
    username: str | None = None
    report: FetchReport | None = None
    error: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


class SettingsIn(BaseModel):
    username: str | None = None
    contact: str | None = None
    stockfish: str | None = None
    language: str | None = None


class ImportIn(BaseModel):
    pgn: str
    color: str | None = None  # "white" / "black"; default: match the username


class FavoriteIn(BaseModel):
    favorite: bool


class FreeGameIn(BaseModel):
    uid: str
    start_fen: str
    moves: list[str]
    # Against the engine: your colour and its level. Neither: you played both sides.
    user_color: str | None = None
    level: int | None = None


class FetchIn(BaseModel):
    months: int = 3
    everything: bool = False


class AnswerIn(BaseModel):
    uci: str
    first_try: bool = True


class RevealIn(BaseModel):
    first_try: bool = True


class EngineMoveIn(BaseModel):
    fen: str
    level: int = 3


class EngineEvalIn(BaseModel):
    fen: str
    depth: int = 16


class EngineGradeIn(BaseModel):
    fen: str  # the position the move was played from
    uci: str
    depth: int = 14


GRADE_CACHE_SIZE = 512


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    """One database connection per request."""
    c = db.connect(request.app.state.db_path)
    try:
        yield c
    finally:
        c.close()


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]


def create_app(
    db_path: str | os.PathLike[str] | None = None,
    *,
    token: str | None = None,
    use_engine: bool = True,
    depth: int = 18,
    thresholds: Thresholds | None = None,
    extra_hosts: set[str] | None = None,
    start_worker: bool = True,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if start_worker:
            worker.start()
        yield
        worker.stop(timeout=10)
        if app.state.engines is not None:
            app.state.engines.close()

    app = FastAPI(
        title="Matemortem", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan
    )
    app.state.db_path = db_path
    app.state.token = token or secrets.token_urlsafe(24)
    app.state.hosts = LOCAL_HOSTS | (extra_hosts or set())
    app.state.fetch_job = FetchJob()

    conn = db.connect(db_path)
    stockfish = db.get_setting(conn, "stockfish")
    db.sync_all_drills(conn)
    conn.close()
    worker = BackgroundWorker(
        db_path,
        stockfish=stockfish,
        use_engine=use_engine,
        limit=chess.engine.Limit(depth=depth),
        thresholds=thresholds or Thresholds(),
    )
    app.state.worker = worker

    def stockfish_setting() -> str | None:
        c = db.connect(app.state.db_path)
        try:
            return db.get_setting(c, "stockfish")
        finally:
            c.close()

    engines = EngineService(stockfish_setting) if use_engine else None
    app.state.engines = engines

    def run_engine(fn: Callable[[chess.engine.SimpleEngine], T]) -> T:
        if engines is None:
            raise HTTPException(503, "engine disabled (--no-engine)")
        try:
            return engines.run(fn)
        except StockfishNotFoundError as exc:
            raise HTTPException(503, str(exc).splitlines()[0]) from None

    @app.middleware("http")
    async def guard(request: Request, call_next):  # type: ignore[no-untyped-def]
        host = urlsplit(f"//{request.headers.get('host', '')}").hostname or ""
        if host not in app.state.hosts:
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and (urlsplit(origin).hostname or "") not in app.state.hosts:
            return JSONResponse({"detail": "forbidden origin"}, status_code=403)
        if request.url.path.startswith("/api/"):
            sent = request.headers.get(TOKEN_HEADER, "")
            if not secrets.compare_digest(sent, app.state.token):
                return JSONResponse({"detail": "missing or wrong token"}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            # Revalidate every time (a cheap 304 when unchanged). Without this
            # a browser may mix cached old modules with new ones after an
            # update, and one missing export leaves the page blank.
            response.headers["Cache-Control"] = "no-cache"
        return response

    # --- page ---------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def index() -> Response:
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(
            html.replace(TOKEN_PLACEHOLDER, app.state.token),
            headers={"Cache-Control": "no-store"},
        )

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # --- status and settings ----------------------------------------------------

    @app.get("/api/status")
    def status(conn: Conn) -> dict[str, Any]:
        counts = dict.fromkeys(("pending", "running", "done", "failed"), 0)
        for row in conn.execute("SELECT status, count(*) FROM games GROUP BY status"):
            counts[row[0]] = row[1]
        p = worker.progress
        job = app.state.fetch_job
        return {
            "version": __version__,
            "queue": counts,
            "worker": {
                "running": worker.running,
                "engine": worker.engine_name,
                "error": str(worker.error) if worker.error else None,
                "progress": (
                    {"game_id": p.game_id, "ply": p.ply, "total_plies": p.total_plies}
                    if p
                    else None
                ),
            },
            "drills": {"due": drills.summary(conn)["due"]},
            "fetch": {
                "running": job.running,
                "username": job.username,
                "error": job.error,
                "report": _report_dict(job.report),
            },
        }

    @app.get("/api/settings")
    def get_settings(conn: Conn) -> dict[str, str | None]:
        return {k: db.get_setting(conn, k) for k in SETTING_KEYS}

    @app.put("/api/settings")
    def put_settings(body: SettingsIn, conn: Conn) -> dict[str, str | None]:
        for key, value in body.model_dump(exclude_unset=True).items():
            if value is None or value == "":
                with conn:
                    conn.execute("DELETE FROM settings WHERE key = ?", (key,))
            else:
                db.set_setting(conn, key, value.strip())
        if "stockfish" in body.model_fields_set:
            worker.stockfish = db.get_setting(conn, "stockfish")
        return {k: db.get_setting(conn, k) for k in SETTING_KEYS}

    @app.post("/api/worker/start")
    def worker_start() -> dict[str, bool]:
        worker.start()
        return {"running": worker.running}

    @app.post("/api/worker/stop")
    def worker_stop() -> dict[str, bool]:
        worker.stop(timeout=30)
        return {"running": worker.running}

    # --- games ----------------------------------------------------------------

    @app.get("/api/games")
    def games(
        conn: Conn,
        group: str = "online",
        result: str | None = None,
        sort: str = "date",
        q: str = "",
    ) -> list[dict[str, Any]]:
        if group not in db.GROUPS or sort not in db.SORTS:
            raise HTTPException(400, "unknown group or sort")
        if result is not None and result not in (*db.OUTCOMES, "decided"):
            raise HTTPException(400, "unknown result")
        rows = db.query_games(conn, group=group, result=result, sort=sort, query=q)
        return [_game_dict(r) for r in rows]

    @app.delete("/api/games/{game_id}")
    def delete_game(game_id: int, conn: Conn) -> dict[str, bool]:
        try:
            found = db.delete_game(conn, game_id)
        except db.NotDeletableError as e:
            raise HTTPException(403, str(e)) from None
        if not found:
            raise HTTPException(404, "no such game")
        return {"deleted": True}

    @app.put("/api/games/{game_id}/favorite")
    def favorite(game_id: int, body: FavoriteIn, conn: Conn) -> dict[str, bool]:
        if not db.set_favorite(conn, game_id, body.favorite):
            raise HTTPException(404, "no such game")
        return {"favorite": body.favorite}

    @app.post("/api/games/free")
    def free_game(body: FreeGameIn, conn: Conn) -> dict[str, Any]:
        if (body.level is None) != (body.user_color is None):
            raise HTTPException(400, "give both user_color and level, or neither")
        if body.user_color not in (None, "white", "black"):
            raise HTTPException(400, "user_color must be white or black")
        if body.level is not None and body.level not in play.LEVELS:
            raise HTTPException(400, "unknown level")
        try:
            game = free_board_game(
                body.start_fen,
                body.moves,
                user_color=None if body.user_color is None else db.parse_color(body.user_color),
                level=body.level,
                uid=body.uid,
            )
        except GameImportError as e:
            raise HTTPException(400, str(e)) from None
        game_id = db.insert_game(conn, game)
        added = game_id is not None
        if game_id is None:
            game_id = db.find_game_id(conn, game.content_key)
        else:
            worker.start()
        return {"id": game_id, "added": added}

    @app.get("/api/games/{game_id}")
    def game(game_id: int, conn: Conn) -> dict[str, Any]:
        row = db.get_game(conn, game_id)
        if row is None:
            raise HTTPException(404, "no such game")
        out = _game_dict(row)
        out["pgn"] = row["pgn"]
        out["moves"] = [_move_dict(m) for m in db.get_moves(conn, game_id)]
        out["comments"] = [_comment_dict(c) for c in db.get_comments(conn, game_id)]
        return out

    @app.delete("/api/games/{game_id}/comments", status_code=204)
    def delete_comment(game_id: int, conn: Conn, ply: int | None = None) -> Response:
        if not db.delete_comment(conn, game_id, ply):
            raise HTTPException(404, "no such comment")
        return Response(status_code=204)

    @app.post("/api/games/{game_id}/reanalyze")
    def reanalyze(game_id: int, conn: Conn) -> dict[str, str]:
        if db.get_game(conn, game_id) is None:
            raise HTTPException(404, "no such game")
        db.requeue(conn, [game_id])
        worker.start()
        return {"status": "pending"}

    @app.post("/api/import")
    def import_pgn(body: ImportIn, conn: Conn) -> dict[str, Any]:
        color = None
        if body.color in ("white", "black"):
            color = db.parse_color(body.color)
        username = db.get_setting(conn, "username")
        added, duplicates, errors = [], 0, []
        for parsed in parse_pgn_text(body.pgn, username=username, color=color):
            if parsed.game is None:
                errors.append({"game": parsed.index, "error": parsed.error})
                continue
            game_id = db.insert_game(conn, parsed.game)
            if game_id is None:
                duplicates += 1
            else:
                added.append(game_id)
        if not added and not duplicates and not errors:
            raise HTTPException(400, "no games found")
        if added:
            worker.start()
        return {"added": added, "duplicates": duplicates, "errors": errors}

    # --- drills -----------------------------------------------------------------

    @app.get("/api/drills/summary")
    def drill_summary(conn: Conn) -> dict[str, Any]:
        return drills.summary(conn)

    @app.get("/api/drills/next")
    def drill_next(
        conn: Conn, category: Annotated[list[str] | None, Query()] = None, exclude: str = ""
    ) -> dict[str, Any] | None:
        skip = [int(x) for x in exclude.split(",") if x.strip().isdigit()]
        row = drills.next_due(conn, categories=category or None, exclude=skip)
        return _drill_dict(conn, row) if row else None

    @app.post("/api/drills/{drill_id}/answer")
    def drill_answer(drill_id: int, body: AnswerIn, conn: Conn) -> dict[str, Any]:
        row = drills.get_drill(conn, drill_id)
        if row is None:
            raise HTTPException(404, "no such drill")
        try:
            move = chess.Move.from_uci(body.uci)
        except ValueError:
            raise HTTPException(400, "bad move") from None
        category = Category(row["category"])

        def check(engine: chess.engine.SimpleEngine | None) -> drills.Verdict:
            return drills.judge(row["fen"], category, move, engine)

        try:
            if category in drills.EXACT and engines is None:
                verdict = check(None)
            elif category in drills.EXACT:
                try:
                    verdict = run_engine(check)
                except HTTPException:
                    verdict = check(None)  # exact drills still work without Stockfish
            else:
                verdict = run_engine(check)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        updated = drills.record_attempt(
            conn, row, body.uci, verdict.correct, scheduled=body.first_try
        )
        return {
            "correct": verdict.correct,
            "answer_san": verdict.answer_san,
            "solutions": verdict.solutions,
            "refutation": verdict.refutation,
            "answer_eval": str(verdict.answer_eval) if verdict.answer_eval else None,
            "best_eval": str(verdict.best_eval) if verdict.best_eval else None,
            "drill": _drill_dict(conn, updated),
        }

    @app.post("/api/drills/{drill_id}/reveal")
    def drill_reveal(drill_id: int, body: RevealIn, conn: Conn) -> dict[str, Any]:
        row = drills.get_drill(conn, drill_id)
        if row is None:
            raise HTTPException(404, "no such drill")
        move = conn.execute(
            "SELECT best_pv, mating_moves FROM moves WHERE game_id = ? AND ply = ?",
            (row["game_id"], row["ply"]),
        ).fetchone()
        if row["category"] == Category.MISSED_MATE_IN_1.value:
            board = chess.Board(row["fen"])
            solutions = [board.san(m) for m in mate_moves(board)]
            line = solutions[:1]
        else:
            line = move["best_pv"].split() if move else []
            solutions = line[:1]
        # Looking at the answer counts as not knowing it.
        updated = drills.record_attempt(conn, row, None, False, scheduled=body.first_try)
        return {"solutions": solutions, "line": line[:8], "drill": _drill_dict(conn, updated)}

    # --- free board ---------------------------------------------------------------

    def playable_board(fen: str) -> chess.Board:
        try:
            board = chess.Board(fen)
        except ValueError:
            raise HTTPException(400, "bad FEN") from None
        if not board.is_valid():
            raise HTTPException(400, "illegal position")
        return board

    @app.post("/api/engine/move")
    def engine_move(body: EngineMoveIn) -> dict[str, Any]:
        board = playable_board(body.fen)
        if board.is_game_over():
            raise HTTPException(400, "the game is over")
        move = run_engine(lambda e: play.engine_move(e, board, body.level))
        return {"uci": move.uci(), "san": board.san(move)}

    @app.post("/api/engine/eval")
    def engine_eval(body: EngineEvalIn) -> dict[str, Any]:
        board = playable_board(body.fen)
        terminal = Evaluation.for_terminal(board)
        if terminal is not None:
            return {"eval": str(terminal), "white_win": terminal.win_percent(chess.WHITE), "pv": []}
        depth = max(1, min(24, body.depth))
        info = run_engine(lambda e: e.analyse(board, chess.engine.Limit(depth=depth)))
        ev = Evaluation.from_pov(info["score"])
        pv = []
        b = board.copy(stack=False)
        for move in info.get("pv", [])[:8]:
            pv.append(b.san(move))
            b.push(move)
        return {"eval": str(ev), "white_win": round(ev.win_percent(chess.WHITE), 1), "pv": pv}

    # Each grade needs the positions before and after the move. While playing,
    # one move's "after" is the next move's "before", so remember recent
    # evaluations and most grades cost one engine search.
    grade_cache: OrderedDict[tuple[str, int], tuple[Evaluation, list[chess.Move]]] = OrderedDict()
    grade_lock = threading.Lock()

    def searched(board: chess.Board, depth: int) -> tuple[Evaluation, list[chess.Move]]:
        terminal = Evaluation.for_terminal(board)
        if terminal is not None:
            return terminal, []
        key = (board.fen(), depth)
        with grade_lock:
            if key in grade_cache:
                grade_cache.move_to_end(key)
                return grade_cache[key]
        info = run_engine(lambda e: e.analyse(board, chess.engine.Limit(depth=depth)))
        result = Evaluation.from_pov(info["score"]), list(info.get("pv", []))
        with grade_lock:
            grade_cache[key] = result
            while len(grade_cache) > GRADE_CACHE_SIZE:
                grade_cache.popitem(last=False)
        return result

    @app.post("/api/engine/grade")
    def engine_grade(body: EngineGradeIn) -> dict[str, Any]:
        board = playable_board(body.fen)
        if board.is_game_over():
            raise HTTPException(400, "the game is over")
        try:
            move = chess.Move.from_uci(body.uci)
        except ValueError:
            raise HTTPException(400, "bad move") from None
        if move not in board.legal_moves:
            raise HTTPException(400, "illegal move")
        depth = max(1, min(20, body.depth))
        before, best_pv = searched(board, depth)
        after_board = board.copy(stack=False)
        after_board.push(move)
        after, _ = searched(after_board, depth)
        best = best_pv[0] if best_pv else None
        grade, drop = grade_move(before, after, board.turn, is_best=move == best)
        line = []
        b = board.copy(stack=False)
        for m in best_pv[:6]:
            line.append(b.san(m))
            b.push(m)
        return {
            "grade": grade.value,
            "drop": round(drop, 1),
            "san": board.san(move),
            "best_uci": best.uci() if best else None,
            "best_pv": line,
            "eval_before": str(before),
            "eval_after": str(after),
            "white_win": round(after.win_percent(chess.WHITE), 1),
        }

    @app.post("/api/fetch", status_code=202)
    def fetch(body: FetchIn, conn: Conn) -> dict[str, Any]:
        username = db.get_setting(conn, "username")
        if not username:
            raise HTTPException(400, "set your Chess.com username first")
        job: FetchJob = app.state.fetch_job
        with job.lock:
            if job.running:
                raise HTTPException(409, "a fetch is already running")
            job.running, job.username, job.report, job.error = True, username, None, None
        contact = db.get_setting(conn, "contact")
        threading.Thread(
            target=_run_fetch,
            args=(app, username, contact, body.months, body.everything),
            name="matemortem-fetch",
            daemon=True,
        ).start()
        return {"running": True}

    return app


def _run_fetch(app: FastAPI, username: str, contact: str | None, months: int, every: bool) -> None:
    job: FetchJob = app.state.fetch_job
    conn = db.connect(app.state.db_path)
    try:
        with ChessComClient(contact=contact) as client:
            job.report = fetch_games(conn, client, username, months=months, everything=every)
        if job.report.added:
            app.state.worker.start()
    except ChessComError as exc:
        job.error = str(exc)
    except Exception as exc:  # noqa: BLE001 - shown in the GUI
        job.error = f"{type(exc).__name__}: {exc}"
    finally:
        conn.close()
        job.running = False


def _comment_dict(c: sqlite3.Row) -> dict[str, Any]:
    return {
        "ply": c["ply"],
        "body": c["body"],
        "author": c["author"],
        "updated_at": c["updated_at"],
    }


def _drill_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "fen": row["fen"],
        "category": row["category"],
        "box": row["box"],
        "due_at": row["due_at"],
        "attempts": row["attempts"],
        "correct": row["correct"],
        "last_result": row["last_result"],
        "played_uci": row["played_uci"],
        "context": drills.drill_context(conn, row),
    }


def _report_dict(r: FetchReport | None) -> dict[str, Any] | None:
    if r is None:
        return None
    return {
        "months_checked": r.months_checked,
        "months_unchanged": r.months_unchanged,
        "added": r.added,
        "duplicates": r.duplicates,
        "skipped": r.skipped,
    }


def _game_dict(r: sqlite3.Row) -> dict[str, Any]:
    keys = r.keys()
    return {
        "id": r["id"],
        "source": r["source"],
        "url": r["url"],
        "white": r["white"],
        "black": r["black"],
        "user_color": r["user_color"],
        "played_at": r["played_at"],
        "time_class": r["time_class"],
        "time_control": r["time_control"],
        "result": r["result"],
        "status": r["status"],
        "error": r["error"],
        "engine": r["engine"],
        "depth": r["depth"],
        "mistakes": r["mistakes"] if "mistakes" in keys else None,
        "mistakes_white": r["mistakes_white"] if "mistakes_white" in keys else None,
        "mistakes_black": r["mistakes_black"] if "mistakes_black" in keys else None,
        "favorite": bool(r["favorite"]),
        "outcome": db.outcome(r),
    }


def _move_dict(m: sqlite3.Row) -> dict[str, Any]:
    def ev(text: str | None) -> dict[str, Any] | None:
        if text is None:
            return None
        e = Evaluation.from_text(text)
        return {
            "text": text,
            "label": str(e),
            "cp": e.cp(),
            "mate": e.mate(),
            "white_win": round(e.win_percent(chess.WHITE), 1),
        }

    return {
        "ply": m["ply"],
        "move_number": m["move_number"],
        "color": m["color"],
        "san": m["san"],
        "uci": m["uci"],
        "fen_before": m["fen_before"],
        "before": ev(m["eval_before"]),
        "after": ev(m["eval_after"]),
        "best_pv": m["best_pv"].split(),
        "reply_pv": m["reply_pv"].split(),
        "category": m["category"],
        "mating_moves": m["mating_moves"].split(),
        "material_lost": m["material_lost"],
        "material_missed": m["material_missed"],
    }
