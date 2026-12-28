"""Mate-in-one detection. Pure python-chess, never uses an engine."""

import io

import chess
import chess.pgn
import pytest

from matemortem.mate import find_mate_in_one_errors, mating_moves
from matemortem.models import Category

# (fullmove number, move played, category, mating moves in SAN)
EXPECTED = {
    "game1": set(),
    "game2": {
        (17, "Be2", Category.ALLOWED_MATE_IN_1, ("Qf7#",)),
    },
    "game3": {
        (52, "Bd4+", Category.MISSED_MATE_IN_1, ("Qc7#",)),
        (66, "Qb4", Category.MISSED_MATE_IN_1, ("Qb2#",)),
        (69, "Qxf3", Category.MISSED_MATE_IN_1, ("Qc2#",)),
        (71, "Qd2+", Category.MISSED_MATE_IN_1, ("Qc2#",)),
    },
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_fixture_mate_in_one_errors_match_exactly(fixture_game, name):
    game, color = fixture_game(name)
    found = {
        (e.move_number, e.san, e.category, tuple(e.mating_moves))
        for e in find_mate_in_one_errors(game, color)
    }
    assert found == EXPECTED[name]


def test_mating_moves_finds_back_rank_mate():
    board = chess.Board("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1")
    assert [board.san(m) for m in mating_moves(board)] == ["Ra8#"]


def test_mating_moves_empty_when_none():
    assert mating_moves(chess.Board()) == []


def test_delivering_mate_is_not_an_error():
    # Scholar's mate: white plays the mate, so nothing is missed or allowed.
    pgn = "1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6 4. Qxf7# 1-0"
    game = chess.pgn.read_game(io.StringIO(pgn))
    assert find_mate_in_one_errors(game, chess.WHITE) == []


def test_playing_a_different_mate_is_not_missed():
    # Two mates are available (Ra8# and Rb8#); playing either one is fine.
    pgn = '[FEN "6k1/5ppp/8/8/8/8/8/RR4K1 w - - 0 1"]\n[SetUp "1"]\n\n1. Rb8# 1-0'
    game = chess.pgn.read_game(io.StringIO(pgn))
    assert find_mate_in_one_errors(game, chess.WHITE) == []


def test_only_users_moves_are_checked(fixture_game):
    # game2: black blunders into Qf7#. Analyzing as white must not report it.
    game, _ = fixture_game("game2")
    assert all(e.move_number != 17 for e in find_mate_in_one_errors(game, chess.WHITE))
