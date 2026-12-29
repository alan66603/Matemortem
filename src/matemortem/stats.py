"""Weakness statistics over the user's analyzed games.

Everything here is counted by the program from stored analysis; the MCP
server hands it to Claude as facts to explain, not to recompute.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass

import chess

from matemortem import db
from matemortem.models import Category

PHASES = ("opening", "middlegame", "endgame")
# At or below this much non-pawn material (both sides, N/B 3, R 5, Q 9) the
# position counts as an endgame: about a rook and a minor piece each.
ENDGAME_MATERIAL = 16
# Moves up to this number, before any endgame, count as the opening.
OPENING_MOVES = 10
_VALUES = {chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}


def piece_material(board: chess.Board) -> int:
    """Non-pawn, non-king material of both sides together."""
    return sum(
        value * len(board.pieces(piece, color))
        for piece, value in _VALUES.items()
        for color in chess.COLORS
    )


def game_phase(fen: str, move_number: int) -> str:
    """opening, middlegame or endgame for the position a move was played from."""
    if piece_material(chess.Board(fen)) <= ENDGAME_MATERIAL:
        return "endgame"
    if move_number <= OPENING_MOVES:
        return "opening"
    return "middlegame"


@dataclass(frozen=True)
class Scope:
    """Which games to count. Dates are ISO strings compared by prefix order,
    so "2026-03" and "2026-03-15" both work."""

    since: str | None = None
    until: str | None = None
    time_class: str | None = None
    include_local: bool = False


def _games(conn: sqlite3.Connection, scope: Scope) -> list[sqlite3.Row]:
    sql = "SELECT * FROM games WHERE status = 'done'"
    args: list[object] = []
    if not scope.include_local:
        sql += f" AND source NOT IN ({','.join('?' * len(db.LOCAL_SOURCES))})"
        args += db.LOCAL_SOURCES
    when = "coalesce(played_at, imported_at)"
    if scope.since:
        sql += f" AND {when} >= ?"
        args.append(scope.since)
    if scope.until:
        # "2026-03" must include every day of March: compare the prefix.
        sql += f" AND substr({when}, 1, ?) <= ?"
        args += [len(scope.until), scope.until]
    if scope.time_class:
        sql += " AND time_class = ?"
        args.append(scope.time_class)
    return conn.execute(sql + f" ORDER BY {when}", args).fetchall()


def _per(count: int, games: int) -> float:
    return round(count / games, 2) if games else 0.0


def weakness_stats(conn: sqlite3.Connection, scope: Scope | None = None) -> dict[str, object]:
    """Mistakes by category, phase, month and time control, and drill results.

    Only the user's own moves count (both sides in a game against yourself).
    """
    scope = scope or Scope()
    games = _games(conn, scope)
    ids = [g["id"] for g in games]
    by_id = {g["id"]: g for g in games}

    outcomes: Counter[str] = Counter(db.outcome(g) for g in games)
    categories: Counter[str] = Counter()
    phase_moves: Counter[str] = Counter()
    phase_mistakes: dict[str, Counter[str]] = {p: Counter() for p in PHASES}
    months: dict[str, dict[str, object]] = {}
    time_classes: dict[str, Counter[str]] = defaultdict(Counter)
    user_moves = 0

    for g in games:
        month = (g["played_at"] or g["imported_at"])[:7]
        m = months.setdefault(month, {"games": 0, "mistakes": 0, "by_category": Counter()})
        m["games"] += 1  # type: ignore[operator]
        time_classes[g["time_class"] or "unknown"]["games"] += 1

    for chunk_start in range(0, len(ids), 500):
        chunk = ids[chunk_start : chunk_start + 500]
        rows = conn.execute(
            f"SELECT game_id, color, move_number, fen_before, category FROM moves "
            f"WHERE game_id IN ({','.join('?' * len(chunk))})",
            chunk,
        )
        for row in rows:
            g = by_id[row["game_id"]]
            if g["user_color"] != "both" and row["color"] != g["user_color"]:
                continue
            user_moves += 1
            phase = game_phase(row["fen_before"], row["move_number"])
            phase_moves[phase] += 1
            cat = row["category"]
            if cat is None:
                continue
            categories[cat] += 1
            phase_mistakes[phase][cat] += 1
            month = months[(g["played_at"] or g["imported_at"])[:7]]
            month["mistakes"] += 1  # type: ignore[operator]
            month["by_category"][cat] += 1  # type: ignore[index]
            time_classes[g["time_class"] or "unknown"]["mistakes"] += 1

    n = len(games)
    total = sum(categories.values())
    return {
        "scope": {
            "since": scope.since,
            "until": scope.until,
            "time_class": scope.time_class,
            "include_local": scope.include_local,
        },
        "games": n,
        "outcomes": dict(outcomes),
        "user_moves": user_moves,
        "mistakes": total,
        "mistakes_per_game": _per(total, n),
        "by_category": [
            {
                "category": c.value,
                "count": categories[c.value],
                "per_game": _per(categories[c.value], n),
                "share": round(categories[c.value] / total, 3) if total else 0.0,
            }
            for c in Category
        ],
        "by_phase": [
            {
                "phase": p,
                "moves": phase_moves[p],
                "mistakes": sum(phase_mistakes[p].values()),
                # Mistakes per 100 of your moves in that phase.
                "per_100_moves": round(100 * sum(phase_mistakes[p].values()) / phase_moves[p], 1)
                if phase_moves[p]
                else 0.0,
                "by_category": dict(phase_mistakes[p]),
            }
            for p in PHASES
        ],
        "by_month": [
            {
                "month": month,
                "games": v["games"],
                "mistakes": v["mistakes"],
                "per_game": _per(v["mistakes"], v["games"]),  # type: ignore[arg-type]
                "by_category": dict(v["by_category"]),  # type: ignore[arg-type]
            }
            for month, v in sorted(months.items())
        ],
        "by_time_class": [
            {
                "time_class": tc,
                "games": v["games"],
                "mistakes": v["mistakes"],
                "per_game": _per(v["mistakes"], v["games"]),
            }
            for tc, v in sorted(time_classes.items())
        ],
        "drills": drill_stats(conn),
    }


def drill_stats(conn: sqlite3.Connection, worst: int = 5) -> dict[str, object]:
    """How the drills go: answers per category and the most-missed drills."""
    by_category = []
    for c in Category:
        row = conn.execute(
            "SELECT count(*) AS drills, coalesce(sum(attempts), 0) AS attempts, "
            "coalesce(sum(correct), 0) AS correct FROM drills WHERE category = ?",
            (c.value,),
        ).fetchone()
        by_category.append(
            {
                "category": c.value,
                "drills": row["drills"],
                "attempts": row["attempts"],
                "correct": row["correct"],
                "accuracy": round(row["correct"] / row["attempts"], 3) if row["attempts"] else None,
            }
        )
    most_missed = [
        {
            "drill_id": r["id"],
            "game_id": r["game_id"],
            "ply": r["ply"],
            "category": r["category"],
            "fen": r["fen"],
            "attempts": r["attempts"],
            "wrong": r["attempts"] - r["correct"],
        }
        for r in conn.execute(
            "SELECT * FROM drills WHERE attempts > correct "
            "ORDER BY attempts - correct DESC, attempts DESC, id LIMIT ?",
            (worst,),
        )
    ]
    return {"by_category": by_category, "most_missed": most_missed}
