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
