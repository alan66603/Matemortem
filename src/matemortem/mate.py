"""Engine-free mate-in-one detection.

Categories 1 and 2 are decided by enumerating every legal move with
python-chess, so the result is exact and does not depend on engine depth.
"""

from __future__ import annotations

from dataclasses import dataclass

import chess
import chess.pgn

from matemortem.models import Category


def mating_moves(board: chess.Board) -> list[chess.Move]:
    """Return every legal move that checkmates immediately, in legal-move order."""
    mates = []
    for move in board.legal_moves:
        board.push(move)
        try:
            if board.is_checkmate():
                mates.append(move)
        finally:
            board.pop()
    return mates


@dataclass(frozen=True)
class MateInOneError:
    ply: int  # 0-based half-move index in the game
    move_number: int  # fullmove number as printed in the PGN
    san: str
    category: Category
    mating_moves: tuple[str, ...]  # SAN, relative to the board that has the mate


def check_move(board: chess.Board, move: chess.Move) -> tuple[Category, list[str]] | None:
    """Classify one move as category 1 or 2, or return None.

    `board` is the position before `move`; it is left unchanged.
    Category 1 is checked first: if the player had a mate and missed it,
    that is reported even if the move also allows a mate in reply.
    """
    own_mates = mating_moves(board)
    if own_mates and move not in own_mates:
        return Category.MISSED_MATE_IN_1, [board.san(m) for m in own_mates]

    board.push(move)
    try:
        if board.is_checkmate():
            return None
        replies = mating_moves(board)
        if replies:
            return Category.ALLOWED_MATE_IN_1, [board.san(m) for m in replies]
        return None
    finally:
        board.pop()


def find_mate_in_one_errors(game: chess.pgn.Game, color: chess.Color) -> list[MateInOneError]:
    """Scan the mainline and report category 1 and 2 errors for `color`'s moves."""
    errors = []
    board = game.board()
    for ply, move in enumerate(game.mainline_moves()):
        if board.turn == color:
            result = check_move(board, move)
            if result is not None:
                category, mates = result
                errors.append(
                    MateInOneError(
                        ply=ply,
                        move_number=board.fullmove_number,
                        san=board.san(move),
                        category=category,
                        mating_moves=tuple(mates),
                    )
                )
        board.push(move)
    return errors
