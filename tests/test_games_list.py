"""Game groups, favourites, filters and search, and free-board games."""

import sqlite3

import chess
import pytest
from fastapi.testclient import TestClient

from matemortem import db
from matemortem.importer import GameImportError, free_board_game, parse_pgn_text
from matemortem.web.app import TOKEN_HEADER, create_app
from tests.conftest import FIXTURES

TOKEN = "t" * 32
START = chess.STARTING_FEN
# White allows mate twice, Black misses it once, then mates.
SELF_PLAY = ["f3", "e5", "g4", "Nc6", "h3", "Qh4#"]


@pytest.fixture
def app(tmp_path):
    return create_app(
        tmp_path / "web.db", token=TOKEN, use_engine=False, extra_hosts={"testserver"}
    )


@pytest.fixture
def client(app):
    with TestClient(app, headers={TOKEN_HEADER: TOKEN}) as c:
        yield c


def _wait_idle(app):
    app.state.worker.join(timeout=30)


# --- migration ---------------------------------------------------------------


def test_upgrade_from_v2_keeps_games_moves_and_drills(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA foreign_keys = ON")
    for number, script in enumerate(db.MIGRATIONS[:2], start=1):
        raw.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
    raw.execute(
        "INSERT INTO games (id, content_key, source, pgn, white, black, user_color, "
        "imported_at, status) VALUES (7, 'k', 'pgn', '1. e4 *', 'a', 'b', 'white', 'now', 'done')"
    )
    raw.execute(
        "INSERT INTO moves (game_id, ply, move_number, color, san, uci, fen_before, category) "
        "VALUES (7, 0, 1, 'white', 'e4', 'e2e4', ?, 'other_mistake')",
        (START,),
    )
    raw.execute(
        "INSERT INTO drills (game_id, ply, fen, category, played_uci, due_at, created_at) "
        "VALUES (7, 0, ?, 'other_mistake', 'e2e4', 'now', 'now')",
        (START,),
    )
    raw.commit()
    raw.close()

    conn = db.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert [tuple(r) for r in conn.execute("SELECT id, favorite, user_color FROM games")] == [
        (7, 0, "white")
    ]
    assert conn.execute("SELECT count(*) FROM moves").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM drills").fetchone()[0] == 1
    # Cascades still work on the rebuilt table.
    with conn:
        conn.execute("DELETE FROM games WHERE id = 7")
    assert conn.execute("SELECT count(*) FROM moves").fetchone()[0] == 0
    conn.close()
    backup = sqlite3.connect(tmp_path / "old.db.v2.bak")
    assert backup.execute("PRAGMA user_version").fetchone()[0] == 2
    assert backup.execute("SELECT count(*) FROM drills").fetchone()[0] == 1
    backup.close()


# --- outcome and search --------------------------------------------------------


@pytest.mark.parametrize(
    ("color", "result", "expected"),
    [
        ("white", "1-0", "win"),
        ("black", "1-0", "loss"),
        ("black", "0-1", "win"),
        ("white", "1/2-1/2", "draw"),
        ("white", "*", "unfinished"),
        ("white", None, "unfinished"),
        ("both", "1-0", "decided"),
        ("both", "1/2-1/2", "draw"),
    ],
)
def test_outcome(color, result, expected):
    assert db.outcome({"user_color": color, "result": result}) == expected


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "list.db")
    text = (FIXTURES / "game3.pgn").read_text(encoding="utf-8")
    (parsed,) = parse_pgn_text(text, color=chess.WHITE)
    g = parsed.game
    db.insert_game(conn=c, game=g)  # id 1, an online game
    c.execute("UPDATE games SET url = 'https://www.chess.com/game/live/123456789' WHERE id = 1")
    c.commit()
    db.insert_game(c, free_board_game(START, ["e4"], user_color=None, level=None, uid="u1"))
    yield c
    c.close()


def test_groups_split_online_and_local(conn):
    assert [r["id"] for r in db.query_games(conn, "online")] == [1]
    assert [r["id"] for r in db.query_games(conn, "local")] == [2]
    assert db.query_games(conn, "favorites") == []
    db.set_favorite(conn, 2, True)
    assert [r["id"] for r in db.query_games(conn, "favorites")] == [2]


@pytest.mark.parametrize(
    "query",
    ["1", "#1", "123456789", "https://www.chess.com/game/live/123456789", "opponent"],
)
def test_search_finds_the_game(conn, query):
    assert [r["id"] for r in db.query_games(conn, "online", query=query)] == [1]


@pytest.mark.parametrize("query", ["2", "#99", "12345", "nobody"])
def test_search_misses(conn, query):
    assert db.query_games(conn, "online", query=query) == []


def test_sort_by_mistakes(tmp_path):
    c = db.connect(tmp_path / "sort.db")
    ids = [
        db.insert_game(c, free_board_game(START, [m], user_color=None, level=None, uid=m))
        for m in ("e4", "d4", "c4")
    ]
    with c:
        for game_id, n in zip(ids, (1, 3, 0), strict=True):
            for ply in range(n):
                c.execute(
                    "INSERT INTO moves (game_id, ply, move_number, color, san, uci, fen_before, "
                    "category) VALUES (?, ?, 1, 'white', 'x', 'x', 'x', 'other_mistake')",
                    (game_id, ply),
                )
    by = lambda s: [r["id"] for r in db.query_games(c, "local", sort=s)]  # noqa: E731
    assert by("mistakes_desc") == [ids[1], ids[0], ids[2]]
    assert by("mistakes_asc") == [ids[2], ids[0], ids[1]]
    c.close()


# --- free-board games ----------------------------------------------------------


def test_free_board_game_headers():
    g = free_board_game(START, ["e4", "e5"], user_color=chess.BLACK, level=4, uid="x")
    assert (g.source, g.white, g.black, g.result) == ("engine", "Stockfish level 4", "Me", "*")
    assert g.user_color == chess.BLACK
    mate = free_board_game(START, SELF_PLAY, user_color=None, level=None, uid="y")
    assert (mate.source, mate.result, mate.user_color) == ("local", "0-1", None)


def test_free_board_game_from_a_set_up_position():
    fen = "6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1"
    g = free_board_game(fen, ["Ra8#"], user_color=None, level=None, uid="z")
    assert '[FEN "6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1"]' in g.pgn
    assert g.result == "1-0"


@pytest.mark.parametrize(
    ("fen", "moves", "uid"),
    [(START, ["e5"], "a"), (START, [], "a"), ("not a fen", ["e4"], "a"), (START, ["e4"], "")],
)
def test_free_board_game_rejects_bad_input(fen, moves, uid):
    with pytest.raises(GameImportError):
        free_board_game(fen, moves, user_color=None, level=None, uid=uid)


def test_export_self_play_analyzes_both_sides_without_drills(app, client):
    body = {"uid": "game-1", "start_fen": START, "moves": SELF_PLAY}
    first = client.post("/api/games/free", json=body).json()
    assert first["added"] is True
    again = client.post("/api/games/free", json=body).json()
    assert again == {"id": first["id"], "added": False}

    _wait_idle(app)
    (row,) = client.get("/api/games", params={"group": "local"}).json()
    assert row["user_color"] == "both" and row["source"] == "local"
    assert row["mistakes_white"] >= 1 and row["mistakes_black"] == 1
    assert row["mistakes"] == row["mistakes_white"] + row["mistakes_black"]
    assert row["outcome"] == "decided"
    assert client.get("/api/games").json() == []  # not with the online games
    assert client.get("/api/drills/summary").json()["total"] == 0

    # Playing on with the same board game stores the longer game as well.
    longer = client.post(
        "/api/games/free", json={**body, "moves": ["e4", "e5"], "uid": "game-2"}
    ).json()
    assert longer["added"] is True


def test_export_engine_game(client):
    body = {
        "uid": "g",
        "start_fen": START,
        "moves": ["e4"],
        "user_color": "white",
        "level": 3,
    }
    r = client.post("/api/games/free", json=body).json()
    game = client.get(f"/api/games/{r['id']}").json()
    assert (game["source"], game["user_color"], game["black"]) == (
        "engine",
        "white",
        "Stockfish level 3",
    )
    assert game["outcome"] == "unfinished"


@pytest.mark.parametrize(
    "extra",
    [
        {"user_color": "white"},
        {"level": 3},
        {"user_color": "red", "level": 3},
        {"user_color": "white", "level": 99},
        {"moves": ["e5"]},
    ],
)
def test_export_rejects_bad_requests(client, extra):
    body = {"uid": "g", "start_fen": START, "moves": ["e4"], **extra}
    assert client.post("/api/games/free", json=body).status_code == 400


def test_favorite_api(client):
    r = client.post("/api/games/free", json={"uid": "f", "start_fen": START, "moves": ["e4"]})
    game_id = r.json()["id"]
    assert client.put(f"/api/games/{game_id}/favorite", json={"favorite": True}).status_code == 200
    assert [g["id"] for g in client.get("/api/games", params={"group": "favorites"}).json()] == [
        game_id
    ]
    assert client.get(f"/api/games/{game_id}").json()["favorite"] is True
    assert client.put("/api/games/999/favorite", json={"favorite": True}).status_code == 404


def test_games_api_filters(client):
    for uid, moves in (("a", SELF_PLAY), ("b", ["e4"])):
        client.post("/api/games/free", json={"uid": uid, "start_fen": START, "moves": moves})
    get = lambda **p: len(client.get("/api/games", params={"group": "local", **p}).json())  # noqa: E731
    assert get() == 2
    assert get(result="unfinished") == 1
    assert get(result="decided") == 1
    assert get(result="win") == 0
    assert client.get("/api/games", params={"group": "bogus"}).status_code == 400
    assert client.get("/api/games", params={"sort": "bogus"}).status_code == 400


def test_delete_local_game_only(app, client):
    r = client.post("/api/games/free", json={"uid": "d", "start_fen": START, "moves": SELF_PLAY})
    game_id = r.json()["id"]
    _wait_idle(app)
    assert client.delete(f"/api/games/{game_id}").json() == {"deleted": True}
    assert client.get(f"/api/games/{game_id}").status_code == 404
    assert client.get("/api/games", params={"group": "local"}).json() == []
    assert client.delete(f"/api/games/{game_id}").status_code == 404

    client.put("/api/settings", json={"username": "me"})
    pgn = (FIXTURES / "game3.pgn").read_text()
    (online_id,) = client.post("/api/import", json={"pgn": pgn}).json()["added"]
    assert client.delete(f"/api/games/{online_id}").status_code == 403
    assert client.get(f"/api/games/{online_id}").status_code == 200


def test_deleted_game_takes_its_moves(conn):
    db.delete_game(conn, 2)
    assert conn.execute("SELECT count(*) FROM moves WHERE game_id = 2").fetchone()[0] == 0
    with pytest.raises(db.NotDeletableError):
        db.delete_game(conn, 1)
