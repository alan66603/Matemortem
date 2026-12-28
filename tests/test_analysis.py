"""Full-game analysis. Engine tests check that a move is flagged and the
broad direction only, never exact scores: those vary across Stockfish versions.
"""

import chess
import pytest

from matemortem.analysis import analyze_game
from matemortem.mate import find_mate_in_one_errors
from matemortem.models import Category
from tests.conftest import USER_COLOR, load_game

GAMES = sorted(USER_COLOR)
EXACT = {Category.MISSED_MATE_IN_1, Category.ALLOWED_MATE_IN_1}
MATERIAL = {Category.HUNG_MATERIAL, Category.MISSED_TACTIC}

# (game, fullmove, move played, acceptable categories)
ENGINE_CASES = [
    # Missed the pawn fork d4.
    ("game1", 15, "O-O", {Category.MISSED_TACTIC}),
    # Qxc2 allows 22.Qh6 with mate in three.
    ("game1", 21, "Qxc2", {Category.ALLOWED_SHORT_MATE}),
    # Missed the discovered attack Bxh2+; Nd7 also drops the g4 bishop to
    # Qg6-Qxg4, so by rule order "hung" is the expected label.
    ("game2", 16, "Nd7", MATERIAL),
    # The c6 knight is left unprotected.
    ("game3", 15, "f3", MATERIAL),
    # Gives the queen away while still winning: mate is only delayed.
    ("game3", 72, "Qb2+", {Category.HUNG_MATERIAL}),
]


@pytest.mark.parametrize("name", GAMES)
def test_without_engine_only_exact_categories_are_reported(name):
    game, color = load_game(name), USER_COLOR[name]
    result = analyze_game(game, color, engine=None)
    found = {(m.ply, m.category) for m in result.mistakes}
    expected = {(e.ply, e.category) for e in find_mate_in_one_errors(game, color)}
    assert found == expected
    assert all(m.before is None and m.after is None for m in result.moves[:-1])


def test_moves_have_consistent_numbering():
    result = analyze_game(load_game("game3"), chess.WHITE, engine=None)
    assert [m.ply for m in result.moves] == list(range(len(result.moves)))
    assert result.moves[0].san == "e4" and result.moves[0].move_number == 1
    assert result.moves[1].color == chess.BLACK and result.moves[1].move_number == 1


@pytest.fixture(scope="module")
def analyzed(engine):
    return {name: analyze_game(load_game(name), USER_COLOR[name], engine) for name in GAMES}


def _move(result, number, san):
    for m in result.moves:
        if m.color == result.color and m.move_number == number:
            assert m.san == san
            return m
    raise AssertionError(f"move {number} not found")


@pytest.mark.engine
@pytest.mark.parametrize(("name", "number", "san", "categories"), ENGINE_CASES)
def test_engine_mistakes_are_flagged(analyzed, name, number, san, categories):
    m = _move(analyzed[name], number, san)
    assert m.category in categories, (m.category, str(m.before), str(m.after))
    assert m.best_move is not None and m.best_move != san
    drop = m.win_drop()
    if (name, number) == ("game3", 72):
        # Still a forced win for White, so the win percentage barely moves.
        assert m.after.win_percent(chess.WHITE) > 95
    else:
        assert drop is not None and drop > 0


@pytest.mark.engine
@pytest.mark.parametrize("name", GAMES)
def test_engine_run_keeps_exact_mate_results(analyzed, name):
    game, color = load_game(name), USER_COLOR[name]
    exact = {(m.ply, m.category) for m in analyzed[name].mistakes if m.category in EXACT}
    assert exact == {(e.ply, e.category) for e in find_mate_in_one_errors(game, color)}


@pytest.mark.engine
def test_scores_are_white_pov(analyzed):
    # Before 16...Nd7 Black (the user) is clearly better: negative for White.
    assert _move(analyzed["game2"], 16, "Nd7").before.cp() < -200
    # Before 15.f3 White (the user) is clearly better: positive for White.
    assert _move(analyzed["game3"], 15, "f3").before.cp() > 200
    # After 21...Qxc2 White mates: positive mate count for White.
    assert _move(analyzed["game1"], 21, "Qxc2").after.mate() > 0
