"""Engine helpers that do not need a Stockfish binary."""

import chess
import chess.engine
import pytest

from matemortem.engine import (
    ENV_VAR,
    Evaluation,
    StockfishNotFoundError,
    find_stockfish,
    win_percent_from_cp,
)


def test_missing_env_path_gives_clear_error(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV_VAR, str(tmp_path / "nope.exe"))
    with pytest.raises(StockfishNotFoundError, match=ENV_VAR):
        find_stockfish()


def test_env_path_to_directory_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV_VAR, str(tmp_path))
    with pytest.raises(StockfishNotFoundError, match="executable itself"):
        find_stockfish()


def test_nothing_configured_explains_how_to_set_it(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.setattr("shutil.which", lambda _: None)
    with pytest.raises(StockfishNotFoundError) as exc:
        find_stockfish()
    assert "stockfishchess.org" in str(exc.value)
    assert "PowerShell" in str(exc.value)


def test_explicit_path_wins_over_env(monkeypatch, tmp_path):
    exe = tmp_path / "sf"
    exe.write_text("")
    monkeypatch.setenv(ENV_VAR, str(tmp_path / "missing"))
    assert find_stockfish(exe) == exe


def test_win_percent_is_symmetric():
    assert win_percent_from_cp(0) == pytest.approx(50.0)
    assert win_percent_from_cp(300) + win_percent_from_cp(-300) == pytest.approx(100.0)
    assert win_percent_from_cp(300) == pytest.approx(75.1, abs=0.1)


def test_black_pov_score_is_stored_as_white_pov():
    # Engine reports +2.00 for Black (side to move): White's view is -2.00.
    ev = Evaluation.from_pov(chess.engine.PovScore(chess.engine.Cp(200), chess.BLACK))
    assert ev.cp() == -200
    assert ev.cp(chess.BLACK) == 200
    assert ev.win_percent(chess.BLACK) > 50 > ev.win_percent(chess.WHITE)
    assert str(ev) == "-2.00"


def test_mate_sign_follows_the_mating_side():
    # Black to move, Black mates in 2.
    ev = Evaluation.from_pov(chess.engine.PovScore(chess.engine.Mate(2), chess.BLACK))
    assert ev.mate() == -2
    assert ev.mate(chess.BLACK) == 2
    assert ev.win_percent(chess.BLACK) == 100.0
    assert ev.win_percent(chess.WHITE) == 0.0
    assert str(ev) == "#-2"


def test_terminal_checkmate():
    board = chess.Board()
    for san in ["f3", "e5", "g4", "Qh4#"]:
        board.push_san(san)
    ev = Evaluation.for_terminal(board)
    assert ev is not None
    assert ev.win_percent(chess.BLACK) == 100.0
    assert ev.win_percent(chess.WHITE) == 0.0
    assert str(ev) == "0-1 (mate)"


def test_terminal_returns_none_for_ongoing_game():
    assert Evaluation.for_terminal(chess.Board()) is None


@pytest.mark.parametrize("text", ["cp 0", "cp -135", "mate 3", "mate -2", "mate +0", "mate -0"])
def test_evaluation_text_round_trip(text):
    ev = Evaluation.from_text(text)
    assert ev.to_text() == text
    assert Evaluation.from_text(ev.to_text()) == ev


def test_terminal_mate_text_keeps_the_winner():
    black_won = Evaluation.from_text("mate -0")
    assert black_won.win_percent(chess.BLACK) == 100.0
    assert Evaluation.from_text("mate +0").win_percent(chess.WHITE) == 100.0


def test_bad_evaluation_text():
    with pytest.raises(ValueError):
        Evaluation.from_text("wdl 1 2 3")
