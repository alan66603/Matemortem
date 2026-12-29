"""Position facts for the MCP server (no engine)."""

import chess
import pytest

from matemortem.position import describe_position, loose_pieces


def test_start_position():
    d = describe_position(chess.STARTING_FEN)
    assert d["side_to_move"] == "white" and d["move_number"] == 1 and not d["in_check"]
    assert len(d["legal_moves"]) == 20 and d["checks"] == [] and d["captures"] == []
    assert d["material"] == {"white": 39, "black": 39, "balance_for_white": 0}
    assert d["pieces"]["white"]["king"] == ["e1"]
    assert d["pieces"]["black"]["knight"] == ["b8", "g8"]
    assert d["board"].splitlines()[0] == "r n b q k b n r"
    assert d["game_over"] is None


def test_mate_in_one_and_the_threat():
    # White to move mates with Ra8, and Black threatens nothing.
    fen = "6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1"
    d = describe_position(fen)
    assert d["mates_in_one"] == ["Ra8#"] and "Ra8#" in d["checks"]
    assert d["opponent_threatens_mate_with"] == []
    # Scholar's mate threat: after 1. e4 e5 2. Qh5 Nc6 3. Bc4, Black to move
    # must see Qxf7#.
    fen = "r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq - 3 3"
    d = describe_position(fen)
    assert d["opponent_threatens_mate_with"] == ["Qxf7#"]
    assert d["mates_in_one"] == []


def test_loose_pieces():
    # The black knight on c6 is attacked by a pawn and the bishop on g4 by a
    # rook, neither defended; the rook on a8 is not attacked.
    fen = "r3k3/8/2n5/3P4/6b1/8/8/4K1R1 b - - 0 1"
    board = chess.Board(fen)
    loose = loose_pieces(board, chess.BLACK)
    assert [(p["square"], p["piece"]) for p in loose] == [("c6", "knight"), ("g4", "bishop")]
    assert loose[0]["attackers"] == ["d5"] and loose[1]["defenders"] == []
    d = describe_position(fen)
    assert d["loose_pieces"]["side_to_move"] == loose


def test_game_over_and_check():
    mated = "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"
    d = describe_position(mated)
    assert d["in_check"] and d["legal_moves"] == []
    assert d["game_over"] == {"reason": "checkmate", "result": "0-1"}
    # No null move while in check, so no threat list.
    assert d["opponent_threatens_mate_with"] == []


@pytest.mark.parametrize("fen", ["nonsense", "4k3/8/8/8/8/8/8/K3K3 w - - 0 1"])
def test_bad_positions(fen):
    with pytest.raises(ValueError):
        describe_position(fen)
