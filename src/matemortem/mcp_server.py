"""MCP server (stdio): lets Claude read Matemortem's analysis and write comments.

Every fact here is worked out by the program: move legality, evaluations,
mistake categories and position facts. Claude explains them; it is told
not to read positions from a FEN by itself. The only writes are comments,
which the GUI shows with the game.
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any, Literal

import chess
import chess.engine
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from matemortem import __version__, db, drills
from matemortem.analysis import grade_move
from matemortem.engine import EngineService, Evaluation, StockfishNotFoundError
from matemortem.models import Category
from matemortem.position import describe_position as position_facts
from matemortem.stats import Scope
from matemortem.stats import weakness_stats as count_weaknesses

CATEGORY_MEANING = {
    Category.MISSED_MATE_IN_1.value: "had a mate in one and played something else",
    Category.ALLOWED_MATE_IN_1.value: "the move let the opponent mate in one",
    Category.ALLOWED_SHORT_MATE.value: "the move let the opponent force mate in 2 or 3",
    Category.MISSED_SHORT_MATE.value: "had a forced mate in 2 or 3 and let it go",
    Category.HUNG_MATERIAL.value: "the move lost 2+ points of material to the best reply",
    Category.MISSED_TACTIC.value: "the best move won 2+ points of material; the move did not",
    Category.OTHER_MISTAKE.value: "the move cut the mover's win chance by 20 points or more",
}

INSTRUCTIONS = f"""\
Matemortem holds the user's chess games (mostly from Chess.com), analyzed by
Stockfish, and drills made from the user's mistakes. The user is a beginner;
their main weakness is mate in one, missed and allowed.

Get facts from the tools and explain them; never work out moves, checks,
mates or material from a FEN yourself, since boards are easy to misread. Use
describe_position for what a position holds and evaluate for "what if I had
played X". Quote moves in SAN as the tools give them.

Moves are numbered by ply: ply 0 is the first move of the game. A move's
"label" is how to name it to the user, such as "14... Nf6".

Mistake categories (only the user's own moves are classified):
{chr(10).join(f"- {k}: {v}" for k, v in CATEGORY_MEANING.items())}

When you have reviewed a game, save_comment writes your comment into
Matemortem, where the user sees it next to the game (ply omitted) or next to
one move. Keep comments short and concrete, in the user's language. A new
comment on the same game or move replaces the old one.
"""

DEFAULT_DEPTH = 16


def _ev(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    e = Evaluation.from_text(text)
    return {"label": str(e), "white_win_percent": round(e.win_percent(chess.WHITE), 1)}


def _label(move_number: int, color: str, san: str) -> str:
    return f"{move_number}. {san}" if color == "white" else f"{move_number}... {san}"


def _game_summary(r: sqlite3.Row) -> dict[str, Any]:
    keys = r.keys()
    return {
        "game_id": r["id"],
        "source": r["source"],
        "url": r["url"],
        "white": r["white"],
        "black": r["black"],
        "user_color": r["user_color"],
        "played_at": r["played_at"],
        "time_class": r["time_class"],
        "time_control": r["time_control"],
        "result": r["result"],
        "outcome": db.outcome(r),
        "status": r["status"],
        "user_mistakes": r["mistakes"] if "mistakes" in keys else None,
        "favorite": bool(r["favorite"]),
    }


def _move(m: sqlite3.Row, user_color: str) -> dict[str, Any]:
    by_user = user_color == "both" or m["color"] == user_color
    mover = chess.WHITE if m["color"] == "white" else chess.BLACK
    out: dict[str, Any] = {
        "ply": m["ply"],
        "label": _label(m["move_number"], m["color"], m["san"]),
        "color": m["color"],
        "by_user": by_user,
        "san": m["san"],
        "fen_before": m["fen_before"],
        "eval_before": _ev(m["eval_before"]),
        "eval_after": _ev(m["eval_after"]),
    }
    if m["eval_before"] and m["eval_after"]:
        before = Evaluation.from_text(m["eval_before"]).win_percent(mover)
        after = Evaluation.from_text(m["eval_after"]).win_percent(mover)
        out["mover_win_percent"] = {"before": round(before, 1), "after": round(after, 1)}
    out["category"] = m["category"]
    if m["category"]:
        out["category_meaning"] = CATEGORY_MEANING[m["category"]]
    if m["mating_moves"]:
        out["mating_moves"] = m["mating_moves"].split()
    out["best_line"] = m["best_pv"].split()
    out["opponent_best_reply_line"] = m["reply_pv"].split()
    if m["material_lost"]:
        out["material_lost"] = m["material_lost"]
    if m["material_missed"]:
        out["material_missed"] = m["material_missed"]
    return out


def _comment(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "ply": r["ply"],
        "comment": r["body"],
        "author": r["author"],
        "updated_at": r["updated_at"],
    }


def _parse_move(board: chess.Board, text: str) -> chess.Move:
    text = text.strip()
    try:
        return board.parse_san(text)
    except ValueError:
        pass
    try:
        move = chess.Move.from_uci(text)
    except ValueError:
        raise ToolError(f"{text!r} is not a move in SAN or UCI") from None
    if move not in board.legal_moves:
        raise ToolError(f"{text} is not legal here")
    return move


def build_server(
    db_path: str | Path | None = None,
    *,
    use_engine: bool = True,
    stockfish: str | None = None,
) -> MCPServer:
    """The Matemortem MCP server over the database at `db_path` (default: the usual one)."""

    @contextmanager
    def connection() -> Iterator[sqlite3.Connection]:
        # One connection per call: the GUI and the worker may write meanwhile.
        conn = db.connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    def stockfish_path() -> str | None:
        if stockfish:
            return stockfish
        with connection() as conn:
            return db.get_setting(conn, "stockfish")

    engines = EngineService(stockfish_path) if use_engine else None

    def run_engine(fn: Callable[[chess.engine.SimpleEngine], Any]) -> Any:
        if engines is None:
            raise ToolError("the engine is turned off for this server (--no-engine)")
        try:
            return engines.run(fn)
        except StockfishNotFoundError as exc:
            raise ToolError(str(exc).splitlines()[0]) from None

    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[None]:
        try:
            yield None
        finally:
            if engines is not None:
                engines.close()

    server = MCPServer(
        "matemortem",
        title="Matemortem",
        description="Chess game reviews and mistake drills, analyzed by Stockfish.",
        instructions=INSTRUCTIONS,
        version=__version__,
        lifespan=lifespan,
        log_level="WARNING",
    )
    read = ToolAnnotations(read_only_hint=True, open_world_hint=False)

    @server.tool(annotations=read)
    def list_games(
        group: Literal["online", "local", "favorites"] = "online",
        result: Literal["win", "loss", "draw", "unfinished", "decided"] | None = None,
        sort: Literal["date", "mistakes_desc", "mistakes_asc"] = "date",
        query: str = "",
        limit: int = 20,
    ) -> dict[str, Any]:
        """List stored games, newest first unless sorted by the user's mistakes.

        group: online (Chess.com and pasted PGN), local (played on Matemortem's
        own board) or favorites. query matches a game id, a Chess.com game id or
        link, or a player name.
        """
        with connection() as conn:
            rows = db.query_games(conn, group, result, sort, query)
        limit = max(1, min(200, limit))
        return {"total": len(rows), "games": [_game_summary(r) for r in rows[:limit]]}

    @server.tool(annotations=read)
    def get_game(game_id: int, all_moves: bool = False) -> dict[str, Any]:
        """One game's review: the user's mistakes with evaluations, the best
        line and the opponent's best reply, plus any saved comments.

        all_moves=true lists every move of both sides and the PGN as well.
        """
        with connection() as conn:
            rows = [r for r in db.list_games(conn) if r["id"] == game_id]
            if not rows:
                raise ToolError(f"no game {game_id}")
            game = rows[0]
            moves = db.get_moves(conn, game_id)
            comments = db.get_comments(conn, game_id)
        out = _game_summary(game)
        if game["status"] != "done":
            out["note"] = f"analysis is {game['status']}" + (
                f": {game['error']}" if game["error"] else ""
            )
        out["engine"] = game["engine"] and f"{game['engine']} depth {game['depth']}"
        out["total_plies"] = len(moves)
        shown = [_move(m, game["user_color"]) for m in moves]
        if not all_moves:
            shown = [m for m in shown if m["by_user"] and m["category"]]
        out["moves" if all_moves else "user_mistakes"] = shown
        if all_moves:
            out["pgn"] = game["pgn"]
        out["comments"] = [_comment(c) for c in comments]
        return out

    @server.tool(annotations=read)
    def weakness_stats(
        since: str | None = None,
        until: str | None = None,
        time_class: str | None = None,
        include_local: bool = False,
    ) -> dict[str, Any]:
        """The user's weaknesses over analyzed games: mistakes by category, by
        game phase (per 100 moves), by month and by time control, plus how the
        drills go (accuracy per category, most-missed drills).

        since/until: dates like "2026-03" or "2026-03-15" (until includes
        that whole month or day). time_class: bullet, blitz, rapid or daily.
        include_local adds games played on Matemortem's own board.
        """
        with connection() as conn:
            stats = count_weaknesses(conn, Scope(since, until, time_class, include_local))
        stats["category_meaning"] = CATEGORY_MEANING
        return stats

    @server.tool(annotations=read)
    def get_drills(
        category: str | None = None,
        game_id: int | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Drills (the user's mistakes as puzzles) with their recent answers,
        most-missed first."""
        if category is not None and category not in CATEGORY_MEANING:
            raise ToolError(f"unknown category {category!r}; use one of {list(CATEGORY_MEANING)}")
        sql = "SELECT * FROM drills WHERE 1 = 1"
        args: list[Any] = []
        if category:
            sql += " AND category = ?"
            args.append(category)
        if game_id is not None:
            sql += " AND game_id = ?"
            args.append(game_id)
        sql += " ORDER BY attempts - correct DESC, attempts DESC, id LIMIT ?"
        args.append(max(1, min(100, limit)))
        out = []
        with connection() as conn:
            for d in conn.execute(sql, args).fetchall():
                ctx = drills.drill_context(conn, d)
                answers = conn.execute(
                    "SELECT answered_at, move_uci, correct FROM drill_attempts "
                    "WHERE drill_id = ? ORDER BY id DESC LIMIT 10",
                    (d["id"],),
                ).fetchall()
                out.append(
                    {
                        "drill_id": d["id"],
                        "game_id": d["game_id"],
                        "ply": d["ply"],
                        "move_played": _label(ctx["move_number"], ctx["color"], ctx["played_san"])  # type: ignore[arg-type]
                        if ctx["played_san"]
                        else None,
                        "category": d["category"],
                        "fen": d["fen"],
                        "box": d["box"],
                        "due_at": d["due_at"],
                        "attempts": d["attempts"],
                        "correct": d["correct"],
                        "recent_answers": [
                            {
                                "at": a["answered_at"],
                                "move": a["move_uci"],
                                "correct": bool(a["correct"]),
                            }
                            for a in answers
                        ],
                    }
                )
        return {"drills": out}

    @server.tool(annotations=read)
    def describe_position(fen: str) -> dict[str, Any]:
        """Facts about a position, computed exactly: side to move, legal moves,
        checks, captures, mates in one, the opponent's mate threats, material
        and loose pieces. Use this instead of reading the FEN yourself."""
        try:
            return position_facts(fen)
        except ValueError as exc:
            raise ToolError(str(exc)) from None

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def evaluate(fen: str, move: str | None = None, depth: int = DEFAULT_DEPTH) -> dict[str, Any]:
        """Ask Stockfish about a position, or about one move from it (SAN or
        UCI), for "what if I had played X". A move is graded best, good,
        inaccuracy, mistake or blunder by how much it cut the mover's win chance."""
        try:
            board = chess.Board(fen)
        except ValueError:
            raise ToolError("bad FEN") from None
        if not board.is_valid():
            raise ToolError("not a legal position")
        if board.is_game_over():
            raise ToolError("the game is over in this position")
        depth = max(1, min(22, depth))
        limit = chess.engine.Limit(depth=depth)

        def search(b: chess.Board) -> tuple[Evaluation, list[chess.Move]]:
            terminal = Evaluation.for_terminal(b)
            if terminal is not None:
                return terminal, []
            info = run_engine(lambda e: e.analyse(b, limit))
            return Evaluation.from_pov(info["score"]), list(info.get("pv", []))

        def san_line(b: chess.Board, moves: list[chess.Move]) -> list[str]:
            b = b.copy(stack=False)
            out = []
            for m in moves[:8]:
                out.append(b.san(m))
                b.push(m)
            return out

        before, pv = search(board)
        out: dict[str, Any] = {
            "side_to_move": "white" if board.turn == chess.WHITE else "black",
            "eval": {
                "label": str(before),
                "white_win_percent": round(before.win_percent(chess.WHITE), 1),
            },
            "best_line": san_line(board, pv),
            "depth": depth,
        }
        if move is None:
            return out
        mv = _parse_move(board, move)
        after_board = board.copy(stack=False)
        after_board.push(mv)
        after, reply = search(after_board)
        grade, drop = grade_move(before, after, board.turn, is_best=bool(pv) and mv == pv[0])
        out["move"] = {
            "san": board.san(mv),
            "grade": grade.value,
            "mover_win_percent_drop": round(drop, 1),
            "eval_after": {
                "label": str(after),
                "white_win_percent": round(after.win_percent(chess.WHITE), 1),
            },
            "opponent_best_reply_line": san_line(after_board, reply),
        }
        return out

    @server.tool(
        annotations=ToolAnnotations(
            destructive_hint=False, idempotent_hint=True, open_world_hint=False
        )
    )
    def save_comment(game_id: int, comment: str, ply: int | None = None) -> dict[str, Any]:
        """Save your comment on a game (ply omitted) or on one move (its ply
        from get_game). The user sees it in Matemortem next to the game or
        move. It replaces an earlier comment on the same game or move."""
        with connection() as conn:
            try:
                row = db.save_comment(conn, game_id, ply, comment)
            except db.CommentError as exc:
                raise ToolError(str(exc)) from None
        return {"saved": _comment(row), "game_id": game_id}

    @server.tool(
        annotations=ToolAnnotations(
            destructive_hint=True, idempotent_hint=True, open_world_hint=False
        )
    )
    def delete_comment(game_id: int, ply: int | None = None) -> dict[str, Any]:
        """Delete the comment on a game (ply omitted) or on one of its moves."""
        with connection() as conn:
            deleted = db.delete_comment(conn, game_id, ply)
        return {"deleted": deleted}

    @server.prompt(title="Review a game")
    def review_game(game_id: str) -> str:
        """Review one game with Matemortem's analysis and save the comments."""
        return (
            f"Review Matemortem game {game_id} for me. Call get_game first. For each of my "
            "mistakes, explain what I missed and how I could have seen it, using "
            "describe_position for the position before the move; do not work out moves "
            "from the FEN yourself. Then save one short comment per mistake with "
            "save_comment (with its ply) and one comment on the whole game, about the "
            "habit that would have helped most."
        )

    @server.prompt(title="Weakness report")
    def weakness_report(since: str = "") -> str:
        """Find the user's main weaknesses and what to practise."""
        span = f" since {since}" if since else ""
        return (
            f"Using Matemortem's weakness_stats{span} and get_drills, tell me my two or three "
            "biggest weaknesses, whether they are getting better month by month, and what "
            "to practise next. Point to example games by id."
        )

    return server


def run(db_path: str | Path | None = None, *, use_engine: bool = True) -> None:
    """Serve over stdio until the client hangs up."""
    build_server(db_path, use_engine=use_engine).run("stdio")
