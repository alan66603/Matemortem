"""Drills: replay your own mistakes, scheduled with Leitner boxes.

Judging an answer:

- Mate-in-one drills (categories 1 and 2) are decided without an engine:
  any checkmating move solves "missed mate in 1"; "allowed mate in 1" is
  solved by a move after which the opponent has no mate in one (and, with
  an engine, that is not much worse than the best move).
- Other drills need the engine: the answer is right when the user's win
  chance after it is within `tolerance` points of the best move's. If the
  best move leads to a forced mate, the answer must keep a forced mate at
  most MATE_SLACK moves slower than the fastest one.

Scheduling: a new drill is due at once. A first-try correct answer moves it
up one box and schedules it INTERVAL_DAYS[box] days later; a wrong answer
(or asking for the solution) sends it back to box 0, due again in
RELEARN_MINUTES, so it comes back the same day. Retries after a wrong
answer are recorded but do not move the drill.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import chess
import chess.engine

from matemortem import db
from matemortem.engine import Evaluation
from matemortem.mate import mating_moves
from matemortem.models import Category

INTERVAL_DAYS = [1, 3, 7, 14, 30]
MAX_BOX = len(INTERVAL_DAYS)
RELEARN_MINUTES = 10
TOLERANCE = 10.0  # win-percentage points behind the best move that still count
JUDGE_LIMIT = chess.engine.Limit(depth=16)
MATE_SLACK = 2  # a mate may take this many moves longer than the fastest one
EXACT = {Category.MISSED_MATE_IN_1, Category.ALLOWED_MATE_IN_1}


class EngineRequired(RuntimeError):
    pass


@dataclass
class Verdict:
    correct: bool
    answer_san: str
    solutions: list[str] = field(default_factory=list)  # SAN of known good moves
    refutation: list[str] = field(default_factory=list)  # opponent's reply line, SAN
    answer_eval: Evaluation | None = None
    best_eval: Evaluation | None = None


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def _now() -> datetime:
    return datetime.now(UTC)


def next_schedule(box: int, correct: bool, now: datetime) -> tuple[int, str]:
    """(new box, due time) after a scheduled attempt."""
    if not correct:
        return 0, _iso(now + timedelta(minutes=RELEARN_MINUTES))
    new_box = min(box + 1, MAX_BOX)
    return new_box, _iso(now + timedelta(days=INTERVAL_DAYS[new_box - 1]))


def _san_line(board: chess.Board, moves: list[chess.Move], limit: int = 8) -> list[str]:
    b = board.copy(stack=False)
    out = []
    for move in moves[:limit]:
        if move not in b.legal_moves:
            break
        out.append(b.san(move))
        b.push(move)
    return out


def judge(
    fen: str,
    category: Category,
    move: chess.Move,
    engine: chess.engine.SimpleEngine | None,
    *,
    limit: chess.engine.Limit = JUDGE_LIMIT,
    tolerance: float = TOLERANCE,
) -> Verdict:
    """Decide whether `move` solves the drill at `fen`. Raises ValueError if illegal."""
    board = chess.Board(fen)
    if move not in board.legal_moves:
        raise ValueError("illegal move")
    color = board.turn
    answer_san = board.san(move)
    after = board.copy(stack=False)
    after.push(move)

    if category not in EXACT and engine is None:
        raise EngineRequired("this drill needs Stockfish to check the answer")

    # Exact part (no engine).
    if category == Category.MISSED_MATE_IN_1:
        mates = mating_moves(board)
        verdict = Verdict(after.is_checkmate(), answer_san, [board.san(m) for m in mates])
        if not verdict.correct and engine is not None:
            info = engine.analyse(after, limit)
            verdict.answer_eval = Evaluation.from_pov(info["score"])
            verdict.refutation = _san_line(after, list(info.get("pv", ())))
        elif not verdict.correct:
            # Without an engine, at least show a mate the opponent has, if any.
            replies = mating_moves(after)
            verdict.refutation = [after.san(replies[0])] if replies else []
        return verdict

    opp_mates = [] if after.is_checkmate() else mating_moves(after)
    if category == Category.ALLOWED_MATE_IN_1 and opp_mates:
        verdict = Verdict(False, answer_san, refutation=[after.san(opp_mates[0])])
        if engine is not None:
            best = engine.analyse(board, limit)
            verdict.best_eval = Evaluation.from_pov(best["score"])
            verdict.solutions = _san_line(board, list(best.get("pv", ())), 1)
        return verdict
    if category == Category.ALLOWED_MATE_IN_1 and engine is None:
        return Verdict(True, answer_san)

    # Engine part.
    assert engine is not None
    best = engine.analyse(board, limit)
    best_eval = Evaluation.from_pov(best["score"])
    best_pv = list(best.get("pv", ()))
    solutions = _san_line(board, best_pv, 1)
    if after.is_game_over():
        answer_eval = Evaluation.for_terminal(after)
        reply_pv: list[chess.Move] = []
    else:
        info = engine.analyse(after, limit)
        answer_eval = Evaluation.from_pov(info["score"])
        reply_pv = list(info.get("pv", ()))
    assert answer_eval is not None

    if best_pv and move == best_pv[0]:
        correct = True
    elif best_eval.win_percent(color) == 100.0 and best_eval.mate(color) is not None:
        # The best line mates: the answer must still force mate, and not
        # much more slowly (else throwing a queen into a long mate passes).
        # After the best move the mate is one move shorter, hence the -1.
        fastest = best_eval.mate(color) - 1
        answer_mate = answer_eval.mate(color)
        correct = (
            answer_mate is not None
            and answer_eval.win_percent(color) == 100.0
            and answer_mate <= fastest + MATE_SLACK
        )
    else:
        drop = best_eval.win_percent(color) - answer_eval.win_percent(color)
        correct = drop <= tolerance

    return Verdict(
        correct,
        answer_san,
        solutions=solutions,
        refutation=[] if correct else _san_line(after, reply_pv),
        answer_eval=answer_eval,
        best_eval=best_eval,
    )


# --- database -----------------------------------------------------------------

PRIORITY_SQL = (
    "CASE category "
    + " ".join(f"WHEN '{c.value}' THEN {c.priority}" for c in Category)
    + " ELSE 99 END"
)


def next_due(
    conn: sqlite3.Connection,
    *,
    categories: list[str] | None = None,
    exclude: list[int] | None = None,
    now: datetime | None = None,
) -> sqlite3.Row | None:
    """The next due drill: mate-in-one categories first, then oldest due."""
    # Only placeholders are interpolated below; values go through `args`.
    sql = "SELECT * FROM drills WHERE due_at <= ?"
    args: list[object] = [_iso(now or _now())]
    if categories:
        sql += f" AND category IN ({','.join('?' * len(categories))})"
        args += categories
    if exclude:
        sql += f" AND id NOT IN ({','.join('?' * len(exclude))})"
        args += exclude
    sql += f" ORDER BY {PRIORITY_SQL}, due_at, id LIMIT 1"
    return conn.execute(sql, args).fetchone()


def get_drill(conn: sqlite3.Connection, drill_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM drills WHERE id = ?", (drill_id,)).fetchone()


def record_attempt(
    conn: sqlite3.Connection,
    drill: sqlite3.Row,
    move_uci: str | None,
    correct: bool,
    *,
    scheduled: bool,
    now: datetime | None = None,
) -> sqlite3.Row:
    """Log an attempt; a scheduled one moves the drill between boxes."""
    now = now or _now()
    with conn:
        conn.execute(
            "INSERT INTO drill_attempts (drill_id, answered_at, move_uci, correct, scheduled) "
            "VALUES (?, ?, ?, ?, ?)",
            (drill["id"], _iso(now), move_uci, int(correct), int(scheduled)),
        )
        if scheduled:
            box, due = next_schedule(drill["box"], correct, now)
            conn.execute(
                "UPDATE drills SET box = ?, due_at = ?, last_result = ?, "
                "attempts = attempts + 1, correct = correct + ? WHERE id = ?",
                (box, due, "correct" if correct else "wrong", int(correct), drill["id"]),
            )
    row = get_drill(conn, drill["id"])
    assert row is not None
    return row


def summary(conn: sqlite3.Connection, now: datetime | None = None) -> dict[str, object]:
    stamp = _iso(now or _now())
    by_category: dict[str, dict[str, int]] = {c.value: {"total": 0, "due": 0} for c in Category}
    for row in conn.execute(
        "SELECT category, count(*) AS total, sum(due_at <= ?) AS due FROM drills GROUP BY category",
        (stamp,),
    ):
        by_category[row["category"]] = {"total": row["total"], "due": row["due"] or 0}
    return {
        "total": sum(v["total"] for v in by_category.values()),
        "due": sum(v["due"] for v in by_category.values()),
        "by_category": by_category,
    }


def drill_context(conn: sqlite3.Connection, drill: sqlite3.Row) -> dict[str, object]:
    """Where the drill comes from, for display."""
    game = db.get_game(conn, drill["game_id"])
    move = conn.execute(
        "SELECT move_number, color, san FROM moves WHERE game_id = ? AND ply = ?",
        (drill["game_id"], drill["ply"]),
    ).fetchone()
    return {
        "game_id": drill["game_id"],
        "white": game["white"] if game else None,
        "black": game["black"] if game else None,
        "played_at": game["played_at"] if game else None,
        "move_number": move["move_number"] if move else None,
        "color": move["color"] if move else None,
        "played_san": move["san"] if move else None,
        "comment": _move_comment(conn, drill["game_id"], drill["ply"]),
    }


def _move_comment(conn: sqlite3.Connection, game_id: int, ply: int) -> str | None:
    row = conn.execute(
        "SELECT body FROM comments WHERE game_id = ? AND ply = ?", (game_id, ply)
    ).fetchone()
    return row["body"] if row else None
