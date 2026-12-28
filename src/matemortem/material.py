"""Material counting along a line of play."""

from __future__ import annotations

from collections.abc import Iterable

import chess

PIECE_VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}


def material_balance(board: chess.Board, color: chess.Color) -> int:
    """`color`'s material minus the opponent's, in pawn units."""
    total = 0
    for piece_type, value in PIECE_VALUES.items():
        total += value * len(board.pieces(piece_type, color))
        total -= value * len(board.pieces(piece_type, not color))
    return total


def material_swing(
    board: chess.Board,
    moves: Iterable[chess.Move],
    color: chess.Color,
    *,
    min_plies: int = 6,
    max_plies: int = 16,
) -> int:
    """Change in `color`'s material balance after playing `moves` from `board`.

    Plays at least `min_plies` (if available), then keeps going while the
    next move is a capture, so the count does not stop in the middle of an
    exchange. `board` is left unchanged.
    """
    start = material_balance(board, color)
    b = board.copy(stack=False)
    played = 0
    for move in moves:
        if played >= max_plies or move not in b.legal_moves:
            break
        # Past the minimum, only follow captures (finish the exchange).
        if played >= min_plies and not b.is_capture(move):
            break
        b.push(move)
        played += 1
    return material_balance(b, color) - start
