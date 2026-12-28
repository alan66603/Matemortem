from pathlib import Path

import chess
import chess.pgn
import pytest

FIXTURES = Path(__file__).parent / "fixtures"

# Which side the user played in each fixture game.
USER_COLOR = {
    "game1": chess.BLACK,
    "game2": chess.BLACK,
    "game3": chess.WHITE,
}


def load_game(name: str) -> chess.pgn.Game:
    with open(FIXTURES / f"{name}.pgn", encoding="utf-8") as f:
        game = chess.pgn.read_game(f)
    assert game is not None, f"could not parse {name}.pgn"
    return game


@pytest.fixture
def fixture_game():
    """Return (game, user_color) for a fixture name."""

    def _load(name: str):
        return load_game(name), USER_COLOR[name]

    return _load


@pytest.fixture(scope="session")
def engine():
    """A Stockfish process, or skip the test if none is configured."""
    from matemortem.engine import StockfishNotFoundError, open_engine

    try:
        eng = open_engine()
    except StockfishNotFoundError as exc:
        pytest.skip(str(exc).splitlines()[0])
    yield eng
    eng.quit()
