"""Engine opponent with adjustable strength for the free board.

Stockfish's UCI_Elo cannot go below about 1320, far above a beginner, so
the low levels combine Skill Level 0, a very shallow search and some random
legal moves. The levels are rough, not calibrated ratings.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

import chess
import chess.engine


@dataclass(frozen=True)
class Level:
    skill: int  # Stockfish "Skill Level", 0-20
    depth: int | None = None
    movetime: float | None = None  # seconds
    random_rate: float = 0.0  # chance of a random legal move instead


LEVELS = {
    1: Level(skill=0, depth=1, random_rate=0.4),
    2: Level(skill=0, depth=2, random_rate=0.2),
    3: Level(skill=0, depth=3, random_rate=0.05),
    4: Level(skill=3, depth=5),
    5: Level(skill=6, depth=8),
    6: Level(skill=10, depth=10),
    7: Level(skill=15, depth=14),
    8: Level(skill=20, movetime=1.0),
}


def engine_move(
    engine: chess.engine.SimpleEngine,
    board: chess.Board,
    level: int,
    *,
    rng: random.Random | None = None,
) -> chess.Move:
    """Pick a move for the side to move at `level` (1 weakest, 8 strongest)."""
    spec = LEVELS[max(1, min(8, level))]
    rng = rng or random.Random()
    legal = list(board.legal_moves)
    if not legal:
        raise ValueError("no legal moves")
    if spec.random_rate and rng.random() < spec.random_rate:
        return rng.choice(legal)
    limit = chess.engine.Limit(depth=spec.depth, time=spec.movetime)
    result = engine.play(board, limit, options={"Skill Level": spec.skill})
    if result.move is None:
        raise RuntimeError("engine returned no move")
    return result.move
