"""Facts about a position, worked out by the program.

Language models misread boards, so the MCP server gives Claude these facts
instead of asking it to read a FEN: whose move it is, the legal moves,
checks, captures, mates in one (for either side) and loose pieces.
"""

from __future__ import annotations

import chess

from matemortem.mate import mating_moves
from matemortem.material import PIECE_VALUES

_NAMES = {
    chess.PAWN: "pawn",
    chess.KNIGHT: "knight",
    chess.BISHOP: "bishop",
    chess.ROOK: "rook",
    chess.QUEEN: "queen",
    chess.KING: "king",
}


def _side(color: chess.Color) -> str:
    return "white" if color == chess.WHITE else "black"


def _pieces(board: chess.Board, color: chess.Color) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for piece_type, name in _NAMES.items():
        squares = sorted(board.pieces(piece_type, color), key=lambda s: (chess.square_file(s), s))
        if squares:
            out[name] = [chess.square_name(s) for s in squares]
    return out


def _material(board: chess.Board, color: chess.Color) -> int:
    return sum(v * len(board.pieces(p, color)) for p, v in PIECE_VALUES.items())


def _threatened_mates(board: chess.Board) -> list[str]:
    """Mates in one the side not to move would have if it were its turn."""
    if board.is_check():
        return []  # a null move is not possible while in check
    b = board.copy(stack=False)
    b.push(chess.Move.null())
    return [b.san(m) for m in mating_moves(b)]


def loose_pieces(board: chess.Board, color: chess.Color) -> list[dict[str, object]]:
    """`color`'s pieces the opponent can win: attacked and undefended, or
    attacked by something worth less. Kings are left out."""
    out = []
    for square, piece in board.piece_map().items():
        if piece.color != color or piece.piece_type == chess.KING:
            continue
        attackers = board.attackers(not color, square)
        if not attackers:
            continue
        defenders = board.attackers(color, square)
        value = PIECE_VALUES[piece.piece_type]
        cheapest = min(PIECE_VALUES.get(board.piece_type_at(a), 100) for a in attackers)
        if defenders and cheapest >= value:
            continue
        out.append(
            {
                "square": chess.square_name(square),
                "piece": _NAMES[piece.piece_type],
                "attackers": sorted(chess.square_name(a) for a in attackers),
                "defenders": sorted(chess.square_name(d) for d in defenders),
            }
        )
    return sorted(out, key=lambda p: -PIECE_VALUES[chess.PIECE_NAMES.index(p["piece"])])


def describe_position(fen: str) -> dict[str, object]:
    """Everything a commentator needs to know about the position, as data.

    Raises ValueError for a bad or impossible FEN.
    """
    board = chess.Board(fen)
    if not board.is_valid():
        raise ValueError(f"not a legal position: {board.status()!r}")
    turn = board.turn
    legal = list(board.legal_moves)
    outcome = board.outcome(claim_draw=True)
    info: dict[str, object] = {
        "fen": board.fen(),
        "side_to_move": _side(turn),
        "move_number": board.fullmove_number,
        "in_check": board.is_check(),
        "game_over": None
        if outcome is None
        else {
            "reason": outcome.termination.name.lower(),
            "result": outcome.result(),
        },
        # Rank 8 first, from White's side; uppercase is White, "." empty.
        "board": str(board),
        "pieces": {"white": _pieces(board, chess.WHITE), "black": _pieces(board, chess.BLACK)},
        "material": {
            "white": _material(board, chess.WHITE),
            "black": _material(board, chess.BLACK),
            "balance_for_white": _material(board, chess.WHITE) - _material(board, chess.BLACK),
        },
        "legal_moves": [board.san(m) for m in legal],
        "checks": [board.san(m) for m in legal if board.gives_check(m)],
        "captures": [board.san(m) for m in legal if board.is_capture(m)],
        "mates_in_one": [board.san(m) for m in mating_moves(board)],
        "opponent_threatens_mate_with": _threatened_mates(board),
        "loose_pieces": {
            "side_to_move": loose_pieces(board, turn),
            "opponent": loose_pieces(board, not turn),
        },
    }
    return info
