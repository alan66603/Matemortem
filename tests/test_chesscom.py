"""Chess.com client and fetcher, against a fake API (no network)."""

from datetime import date

import httpx
import pytest

from matemortem import db
from matemortem.chesscom import (
    DEFAULT_USER_AGENT,
    ChessComClient,
    ChessComError,
    PlayerNotFoundError,
)
from matemortem.fetcher import fetch_games, select_archives
from matemortem.importer import parse_pgn_text
from tests.conftest import FIXTURES

BASE = "https://api.chess.com/pub/player/testuser/games"
MONTHS = [f"{BASE}/2026/{m:02d}" for m in (8, 9, 10, 11, 12)]


def _pgn(fixture: str, white: str, black: str, utc_time: str) -> str:
    text = (FIXTURES / f"{fixture}.pgn").read_text()
    return (
        text.replace('[White "Opponent"]', f'[White "{white}"]')
        .replace('[White "Me"]', f'[White "{white}"]')
        .replace('[Black "Me"]', f'[Black "{black}"]')
        .replace('[Black "Opponent"]', f'[Black "{black}"]')
        .replace("[Result", f'[UTCDate "2026.11.03"]\n[UTCTime "{utc_time}"]\n[Result', 1)
    )


def _api_game(n: int, pgn: str, rules: str = "chess") -> dict:
    # Same shape as the live API (see matemortem.chesscom docstring).
    return {
        "url": f"https://www.chess.com/game/live/{1000 + n}",
        "pgn": pgn,
        "time_control": "600",
        "end_time": 1793000000 + n,
        "rated": True,
        "tcn": "",
        "uuid": f"00000000-0000-0000-0000-{n:012d}",
        "initial_setup": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
        "fen": "",
        "time_class": "rapid",
        "rules": rules,
        "white": {"rating": 400, "result": "win", "username": "x", "uuid": "a"},
        "black": {"rating": 400, "result": "checkmated", "username": "y", "uuid": "b"},
    }


GAMES = {
    MONTHS[-2]: [
        _api_game(1, _pgn("game3", "TestUser", "rival1", "10:00:00")),
        _api_game(2, _pgn("game1", "rival2", "TestUser", "11:00:00"), rules="chess960"),
    ],
    MONTHS[-1]: [
        _api_game(3, _pgn("game2", "rival3", "TestUser", "12:00:00")),
        _api_game(4, _pgn("game1", "rival2", "TestUser", "13:00:00")),
    ],
}


class FakeApi:
    def __init__(self, *, fail_first: int = 0, status_first: int = 429, retry_after: str = "3"):
        self.requests: list[httpx.Request] = []
        self.fail_first = fail_first
        self.status_first = status_first
        self.retry_after = retry_after

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_first > 0:
            self.fail_first -= 1
            return httpx.Response(self.status_first, headers={"Retry-After": self.retry_after})
        url = str(request.url)
        if url == f"{BASE}/archives":
            return httpx.Response(200, json={"archives": MONTHS})
        if "nobody" in url:
            return httpx.Response(404, json={"code": 0, "message": "User not found."})
        if url in MONTHS:
            etag = f'W/"{url[-7:]}"'
            if request.headers.get("If-None-Match") == etag:
                return httpx.Response(304)
            return httpx.Response(200, json={"games": GAMES.get(url, [])}, headers={"ETag": etag})
        return httpx.Response(404, json={})


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def _client(api, sleeps=None):
    sleep = sleeps.append if sleeps is not None else (lambda seconds: None)
    return ChessComClient(transport=httpx.MockTransport(api), sleep=sleep)


def test_user_agent_and_lowercase_username():
    api = FakeApi()
    with _client(api) as client:
        client.archives("TestUser")
    assert api.requests[0].headers["User-Agent"] == DEFAULT_USER_AGENT
    assert str(api.requests[0].url) == f"{BASE}/archives"


def test_contact_is_added_to_user_agent():
    api = FakeApi()
    with ChessComClient(transport=httpx.MockTransport(api), contact="me@example.com") as c:
        c.archives("testuser")
    assert api.requests[0].headers["User-Agent"] == f"{DEFAULT_USER_AGENT} (me@example.com)"


def test_unknown_player():
    with _client(FakeApi()) as client, pytest.raises(PlayerNotFoundError):
        client.archives("nobody")


def test_429_waits_for_retry_after():
    sleeps = []
    api = FakeApi(fail_first=2, retry_after="3")
    with _client(api, sleeps) as client:
        assert client.archives("testuser") == MONTHS
    assert sleeps == [3.0, 3.0]


def test_server_errors_back_off_exponentially_then_give_up():
    sleeps = []
    api = FakeApi(fail_first=99, status_first=503, retry_after="")
    client = ChessComClient(transport=httpx.MockTransport(api), sleep=sleeps.append, max_retries=3)
    with client, pytest.raises(ChessComError, match="503"):
        client.archives("testuser")
    assert sleeps == [1.0, 2.0, 4.0]
    assert len(api.requests) == 4


DEC_2026 = date(2026, 12, 28)


def test_select_archives_counts_calendar_months():
    sparse = [f"{BASE}/2023/07", f"{BASE}/2024/02", f"{BASE}/2026/11", f"{BASE}/2026/12"]
    # Only months with games have archives; 2023 and 2024 are not "recent".
    assert select_archives(sparse, set(), months=3, everything=False, today=DEC_2026) == sparse[2:]
    assert select_archives(sparse, set(), months=1, everything=False, today=DEC_2026) == sparse[3:]
    # Across a year boundary: Jan 2027 with 3 months reaches back to Nov 2026.
    jan = date(2027, 1, 5)
    assert select_archives(sparse, set(), months=3, everything=False, today=jan) == sparse[2:]
    assert select_archives(sparse, set(), months=0, everything=False, today=DEC_2026) == []


def test_select_archives_after_a_previous_fetch():
    assert select_archives(MONTHS, {MONTHS[1]}, months=3, everything=False) == MONTHS[1:]
    assert select_archives(MONTHS, {MONTHS[-1]}, months=3, everything=True) == MONTHS


def test_fetch_imports_standard_games_only(conn):
    with _client(FakeApi()) as client:
        report = fetch_games(conn, client, "TestUser", months=2, today=DEC_2026)
    assert (report.added, report.duplicates, report.months_checked) == (3, 0, 2)
    games = {g["url"]: g for g in db.list_games(conn)}
    assert set(games) == {
        "https://www.chess.com/game/live/1001",
        "https://www.chess.com/game/live/1003",
        "https://www.chess.com/game/live/1004",
    }
    assert report.skipped == {"variant chess960": 1}
    g1 = games["https://www.chess.com/game/live/1001"]
    assert (g1["user_color"], g1["source"], g1["time_class"]) == ("white", "chesscom", "rapid")
    assert g1["chesscom_uuid"] == "00000000-0000-0000-0000-000000000001"
    assert games["https://www.chess.com/game/live/1003"]["user_color"] == "black"


def test_refetch_uses_etags_and_only_recent_months(conn):
    with _client(FakeApi()) as client:
        fetch_games(conn, client, "testuser", months=2, today=DEC_2026)
    api = FakeApi()
    with _client(api) as client:
        report = fetch_games(conn, client, "testuser")
    month_requests = [r for r in api.requests if not str(r.url).endswith("archives")]
    # Only the newest month fetched before, sent with its ETag.
    assert [str(r.url) for r in month_requests] == [MONTHS[-1]]
    assert month_requests[0].headers["If-None-Match"] == 'W/"2026/12"'
    assert (report.months_unchanged, report.added) == (1, 0)


def test_pasted_pgn_and_fetched_game_are_the_same_game(conn):
    (pasted,) = parse_pgn_text(_pgn("game2", "rival3", "TestUser", "12:00:00"), username="testuser")
    assert db.insert_game(conn, pasted.game) is not None
    with _client(FakeApi()) as client:
        report = fetch_games(conn, client, "testuser", months=1, today=DEC_2026)
    assert report.duplicates == 1
    assert len(db.list_games(conn)) == 2  # pasted game2 + fetched game1 copy
