import random

import chess
import pytest
from fastapi.testclient import TestClient

from matemortem.play import LEVELS, engine_move
from matemortem.web.app import TOKEN_HEADER, create_app

TOKEN = "t"


def test_levels_cover_one_to_eight():
    assert sorted(LEVELS) == list(range(1, 9))
    assert LEVELS[1].random_rate > LEVELS[2].random_rate > LEVELS[3].random_rate


class FakeEngine:
    def __init__(self):
        self.calls = 0

    def play(self, board, limit, options):
        self.calls += 1
        return type("R", (), {"move": next(iter(board.legal_moves))})()


def test_random_moves_skip_the_engine():
    rng = random.Random(1)
    fake = FakeEngine()
    moves = [engine_move(fake, chess.Board(), 1, rng=rng) for _ in range(200)]
    assert all(m in chess.Board().legal_moves for m in moves)
    assert 40 < 200 - fake.calls < 120  # about 40% random


def test_strongest_level_always_asks_the_engine():
    fake = FakeEngine()
    for _ in range(20):
        engine_move(fake, chess.Board(), 8)
    assert fake.calls == 20


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "p.db", token=TOKEN, extra_hosts={"testserver"}, start_worker=False)
    with TestClient(app, headers={TOKEN_HEADER: TOKEN}) as c:
        yield c


def test_bad_positions_are_rejected(client):
    assert client.post("/api/engine/move", json={"fen": "nonsense"}).status_code == 400
    two_white_kings = "4k3/8/8/8/8/8/8/K3K3 w - - 0 1"
    assert client.post("/api/engine/move", json={"fen": two_white_kings}).status_code == 400
    mated = "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"
    assert client.post("/api/engine/move", json={"fen": mated}).status_code == 400
    ev = client.post("/api/engine/eval", json={"fen": mated}).json()
    assert ev["eval"] == "0-1 (mate)"


@pytest.mark.engine
def test_engine_replies_with_a_legal_move(client, engine):
    for level in (1, 4, 8):
        r = client.post("/api/engine/move", json={"fen": chess.STARTING_FEN, "level": level}).json()
        assert chess.Move.from_uci(r["uci"]) in chess.Board().legal_moves


@pytest.mark.engine
def test_eval_finds_the_mate(client, engine):
    fen = "6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1"
    r = client.post("/api/engine/eval", json={"fen": fen, "depth": 10}).json()
    assert r["eval"] == "#1" and r["pv"][0] == "Ra8#"


def ev(cp=None, mate=None):
    from matemortem.engine import Evaluation

    return Evaluation(chess.engine.Cp(cp) if mate is None else chess.engine.Mate(mate))


def test_grade_steps_follow_the_win_drop():
    from matemortem.analysis import grade_move
    from matemortem.engine import win_percent_from_cp
    from matemortem.models import Grade

    def cp_for(win):  # centipawns that give White this win percentage
        lo, hi = -3000.0, 3000.0
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if win_percent_from_cp(mid) < win else (lo, mid)
        return round(lo)

    start = ev(cp_for(70))
    cases = [
        (69, Grade.GOOD),
        (62, Grade.GOOD),
        (58, Grade.INACCURACY),
        (48, Grade.MISTAKE),
        (38, Grade.BLUNDER),
    ]
    for win, expected in cases:
        grade, drop = grade_move(start, ev(cp_for(win)), chess.WHITE, is_best=False)
        assert grade == expected, (win, drop)
    # Black's view of the same numbers: White's drop is Black's gain.
    assert grade_move(start, ev(cp_for(38)), chess.BLACK, is_best=False)[0] == Grade.GOOD
    # The engine's first choice is "best" whatever the noise in the search.
    assert grade_move(start, ev(cp_for(66)), chess.WHITE, is_best=True)[0] == Grade.BEST


def test_grade_handles_mates():
    from matemortem.analysis import grade_move
    from matemortem.models import Grade

    # Throwing away a forced mate for an equal position is a blunder...
    assert grade_move(ev(mate=3), ev(0), chess.WHITE, is_best=False)[0] == Grade.BLUNDER
    # ...a slower mate is still fine, and a lost position cannot get worse.
    assert grade_move(ev(mate=2), ev(mate=5), chess.WHITE, is_best=False)[0] == Grade.GOOD
    assert grade_move(ev(mate=-2), ev(mate=-1), chess.WHITE, is_best=False)[0] == Grade.GOOD


def test_grade_rejects_bad_input(client):
    url = "/api/engine/grade"
    assert client.post(url, json={"fen": "nonsense", "uci": "e2e4"}).status_code == 400
    assert client.post(url, json={"fen": chess.STARTING_FEN, "uci": "zz"}).status_code == 400
    assert client.post(url, json={"fen": chess.STARTING_FEN, "uci": "e2e5"}).status_code == 400
    mated = "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"
    assert client.post(url, json={"fen": mated, "uci": "a2a3"}).status_code == 400


@pytest.mark.engine
def test_grade_spots_best_and_blunder(client, engine):
    url = "/api/engine/grade"
    fen = "6k1/3p1ppp/8/8/8/8/3q1PPP/R5K1 w - - 0 1"  # Ra8 mates; else Black wins
    r = client.post(url, json={"fen": fen, "uci": "a1a8", "depth": 10}).json()
    assert r["grade"] == "best" and r["san"] == "Ra8#" and r["eval_after"] == "1-0 (mate)"
    r = client.post(url, json={"fen": fen, "uci": "a1b1", "depth": 10}).json()
    assert r["grade"] == "blunder" and r["best_pv"][0] == "Ra8#" and r["best_uci"] == "a1a8"
    # Giving away the queen for nothing.
    fen = "rnbqkbnr/ppp2ppp/8/3pp3/4P3/5Q2/PPPP1PPP/RNB1KBNR w KQkq - 0 3"
    r = client.post(url, json={"fen": fen, "uci": "f3f7", "depth": 10}).json()
    assert r["grade"] == "blunder" and r["drop"] >= 30
