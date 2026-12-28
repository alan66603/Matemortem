import chess

from matemortem.material import material_balance, material_swing


def _line(board: chess.Board, sans: list[str]) -> list[chess.Move]:
    b = board.copy()
    moves = []
    for san in sans:
        moves.append(b.push_san(san))
    return moves


def test_start_position_is_even():
    assert material_balance(chess.Board(), chess.WHITE) == 0


def test_balance_is_antisymmetric():
    board = chess.Board("4k3/8/8/8/8/8/8/3QK3 w - - 0 1")
    assert material_balance(board, chess.WHITE) == 9
    assert material_balance(board, chess.BLACK) == -9


def test_swing_counts_a_won_piece():
    # 1.Bxf7+ Kxf7 is a bishop for a pawn: -2 for White.
    board = chess.Board("rnbqkbnr/pppp1ppp/8/4p3/2B1P3/8/PPPP1PPP/RNBQK1NR w KQkq - 0 1")
    moves = _line(board, ["Bxf7+", "Kxf7"])
    assert material_swing(board, moves, chess.WHITE) == -2
    assert material_swing(board, moves, chess.BLACK) == 2


def test_swing_does_not_stop_mid_exchange():
    # With min_plies=1 the count would stop after Nxd5 (+1). Captures keep it
    # going through Qxd5 Rxd5, so the result is pawn + queen - knight.
    board = chess.Board("3qk3/8/8/3p4/8/2N5/8/3RK3 w - - 0 1")
    moves = _line(board, ["Nxd5", "Qxd5", "Rxd5", "Ke7"])
    assert material_swing(board, moves, chess.WHITE, min_plies=1) == 1 + 9 - 3


def test_swing_ignores_illegal_tail():
    board = chess.Board()
    moves = [chess.Move.from_uci("e2e4"), chess.Move.from_uci("e2e4")]
    assert material_swing(board, moves, chess.WHITE) == 0
