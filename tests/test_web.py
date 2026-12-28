"""Local web API. The worker runs without an engine here."""

import chess
import pytest
from fastapi.testclient import TestClient

from matemortem import db
from matemortem.importer import parse_pgn_text
from matemortem.mate import mating_moves
from matemortem.web.app import TOKEN_HEADER, create_app
from tests.conftest import FIXTURES

TOKEN = "test-token"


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


def test_index_embeds_the_token(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert f'content="{TOKEN}"' in resp.text
    assert resp.headers["cache-control"] == "no-store"


def test_static_files_are_served(client):
    assert client.get("/static/vendor/chess.js").status_code == 200
    assert client.get("/static/pieces/cburnett/wK.svg").status_code == 200


def test_static_files_are_revalidated(client):
    # An update must never leave the browser running old modules with new ones.
    first = client.get("/static/js/app.js")
    assert first.headers["cache-control"] == "no-cache"
    again = client.get("/static/js/app.js", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


def test_api_requires_the_token(app):
    with TestClient(app) as c:
        assert c.get("/api/status").status_code == 403
        assert c.get("/api/status", headers={TOKEN_HEADER: "wrong"}).status_code == 403


def test_foreign_host_is_rejected(app):
    # DNS rebinding: a remote name resolving to 127.0.0.1.
    with TestClient(app, base_url="http://evil.example", headers={TOKEN_HEADER: TOKEN}) as c:
        assert c.get("/").status_code == 403


def test_foreign_origin_is_rejected(client):
    resp = client.post("/api/worker/start", headers={"Origin": "https://evil.example"})
    assert resp.status_code == 403


def test_local_origin_is_allowed(client):
    resp = client.get("/api/status", headers={"Origin": "http://127.0.0.1:8631"})
    assert resp.status_code == 200


def test_settings_round_trip(client):
    assert client.put("/api/settings", json={"username": " Me "}).json()["username"] == "Me"
    assert client.get("/api/settings").json()["username"] == "Me"
    assert client.put("/api/settings", json={"username": ""}).json()["username"] is None


def test_import_queues_and_worker_analyzes(app, client):
    client.put("/api/settings", json={"username": "me"})
    pgn = (FIXTURES / "game3.pgn").read_text()
    resp = client.post("/api/import", json={"pgn": pgn}).json()
    assert len(resp["added"]) == 1 and resp["errors"] == []
    assert client.post("/api/import", json={"pgn": pgn}).json()["duplicates"] == 1

    _wait_idle(app)
    status = client.get("/api/status").json()
    assert status["queue"]["done"] == 1 and status["worker"]["error"] is None

    game_id = resp["added"][0]
    game = client.get(f"/api/games/{game_id}").json()
    assert game["user_color"] == "white" and game["mistakes"] is None
    m52 = next(m for m in game["moves"] if m["move_number"] == 52 and m["color"] == "white")
    assert (m52["san"], m52["category"], m52["mating_moves"]) == (
        "Bd4+",
        "missed_mate_in_1",
        ["Qc7#"],
    )
    assert client.get("/api/games").json()[0]["mistakes"] == 4


def test_import_reports_per_game_errors(client):
    resp = client.post("/api/import", json={"pgn": (FIXTURES / "game1.pgn").read_text()})
    assert resp.json()["errors"][0]["game"] == 1
    junk = client.post("/api/import", json={"pgn": "nonsense"}).json()
    assert junk["added"] == [] and junk["errors"][0]["error"] == "no moves"
    assert client.post("/api/import", json={"pgn": "  "}).status_code == 400


def test_import_with_explicit_color(app, client):
    pgn = (FIXTURES / "game2.pgn").read_text()
    resp = client.post("/api/import", json={"pgn": pgn, "color": "black"}).json()
    _wait_idle(app)
    assert client.get(f"/api/games/{resp['added'][0]}").json()["user_color"] == "black"


def test_unknown_game_is_404(client):
    assert client.get("/api/games/99").status_code == 404
    assert client.post("/api/games/99/reanalyze").status_code == 404


def test_fetch_needs_a_username(client):
    assert client.post("/api/fetch", json={}).status_code == 400


def test_terminal_evaluation_is_exposed(app, client):
    pgn = (FIXTURES / "game2.pgn").read_text()
    gid = client.post("/api/import", json={"pgn": pgn, "color": "black"}).json()["added"][0]
    _wait_idle(app)
    last = client.get(f"/api/games/{gid}").json()["moves"][-1]
    assert last["san"] == "Qf7#"
    assert last["after"]["white_win"] == 100.0 and last["after"]["text"] == "mate +0"


def test_worker_engine_error_is_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCKFISH_PATH", str(tmp_path / "missing"))
    app = create_app(tmp_path / "e.db", token=TOKEN, extra_hosts={"testserver"})
    with TestClient(app, headers={TOKEN_HEADER: TOKEN}) as c:
        app.state.worker.join(timeout=30)
        assert "Stockfish not found" in c.get("/api/status").json()["worker"]["error"]


def test_database_is_shared_with_cli(tmp_path):
    path = tmp_path / "shared.db"
    app = create_app(path, token=TOKEN, use_engine=False, extra_hosts={"testserver"})
    with TestClient(app, headers={TOKEN_HEADER: TOKEN}) as c:
        c.put("/api/settings", json={"username": "me"})
    assert db.get_setting(db.connect(path), "username") == "me"


# --- drills -------------------------------------------------------------------


def _import_and_analyze(app, client, name, color):
    pgn = (FIXTURES / f"{name}.pgn").read_text()
    gid = client.post("/api/import", json={"pgn": pgn, "color": color}).json()["added"][0]
    _wait_idle(app)
    return gid


def test_drill_flow_without_engine(app, client):
    _import_and_analyze(app, client, "game3", "white")
    assert client.get("/api/status").json()["drills"]["due"] == 4
    summary = client.get("/api/drills/summary").json()
    assert summary["by_category"]["missed_mate_in_1"] == {"total": 4, "due": 4}

    drill = client.get("/api/drills/next").json()
    assert drill["category"] == "missed_mate_in_1"
    assert drill["context"]["color"] == "white"

    wrong = client.post(f"/api/drills/{drill['id']}/answer", json={"uci": drill["played_uci"]})
    body = wrong.json()
    assert body["correct"] is False and body["solutions"]
    assert body["drill"]["box"] == 0 and body["drill"]["last_result"] == "wrong"

    # Retry with the right answer: logged, but the schedule stays put.
    board = chess.Board(drill["fen"])
    mate = board.parse_san(body["solutions"][0]).uci()
    retry = client.post(
        f"/api/drills/{drill['id']}/answer", json={"uci": mate, "first_try": False}
    ).json()
    assert retry["correct"] is True and retry["drill"]["box"] == 0

    nxt = client.get("/api/drills/next", params={"exclude": str(drill["id"])}).json()
    assert nxt["id"] != drill["id"]
    first = client.post(f"/api/drills/{nxt['id']}/answer", json={"uci": _mate_uci(nxt)}).json()
    assert first["correct"] and first["drill"]["box"] == 1


def _mate_uci(drill):
    return mating_moves(chess.Board(drill["fen"]))[0].uci()


def test_drill_reveal_counts_as_wrong(app, client):
    _import_and_analyze(app, client, "game3", "white")
    drill = client.get("/api/drills/next").json()
    body = client.post(f"/api/drills/{drill['id']}/reveal", json={}).json()
    assert body["solutions"] and body["drill"]["last_result"] == "wrong"


def test_drill_filters_by_category(app, client):
    _import_and_analyze(app, client, "game2", "black")
    _import_and_analyze(app, client, "game3", "white")
    got = client.get("/api/drills/next", params={"category": "allowed_mate_in_1"}).json()
    assert got["category"] == "allowed_mate_in_1"
    none = client.get("/api/drills/next", params={"category": "hung_material"})
    assert none.status_code == 200 and none.json() is None


def test_drill_errors(app, client):
    _import_and_analyze(app, client, "game3", "white")
    drill = client.get("/api/drills/next").json()
    assert client.post(f"/api/drills/{drill['id']}/answer", json={"uci": "zz"}).status_code == 400
    assert client.post(f"/api/drills/{drill['id']}/answer", json={"uci": "a1a8"}).status_code == 400
    assert client.post("/api/drills/999/answer", json={"uci": "e2e4"}).status_code == 404


def _engine_drill(path, fen, category):
    conn = db.connect(path)
    (parsed,) = parse_pgn_text((FIXTURES / "game3.pgn").read_text(), color=chess.WHITE)
    gid = db.insert_game(conn, parsed.game)
    with conn:
        conn.execute(
            "INSERT INTO drills (game_id, ply, fen, category, played_uci, due_at, created_at) "
            "VALUES (?, 28, ?, ?, 'f2f3', ?, ?)",
            (gid, fen, category, LONG_AGO, LONG_AGO),
        )
        # The mistake the drill comes from, so drill syncing keeps it.
        conn.execute(
            "INSERT INTO moves (game_id, ply, move_number, color, san, uci, fen_before, category) "
            "VALUES (?, 28, 15, 'white', 'f3', 'f2f3', ?, ?)",
            (gid, fen, category),
        )
        conn.execute("UPDATE games SET status = 'done' WHERE id = ?", (gid,))
    conn.close()


G3_15 = "r1b1k2r/2p2ppp/p1N1q3/3p4/3Pn3/P7/2P2PPP/R1BQR1K1 w kq - 3 15"
LONG_AGO = "2000-01-01T00:00:00+00:00"


def test_engine_drill_without_engine_is_503(tmp_path):
    path = tmp_path / "x.db"
    _engine_drill(path, G3_15, "hung_material")
    app = create_app(path, token=TOKEN, use_engine=False, extra_hosts={"testserver"})
    with TestClient(app, headers={TOKEN_HEADER: TOKEN}) as c:
        drill = c.get("/api/drills/next").json()
        assert c.post(f"/api/drills/{drill['id']}/answer", json={"uci": "c6b4"}).status_code == 503


@pytest.mark.engine
def test_engine_drill_is_judged(tmp_path, engine):
    path = tmp_path / "x.db"
    _engine_drill(path, G3_15, "hung_material")
    app = create_app(path, token=TOKEN, extra_hosts={"testserver"}, start_worker=False)
    with TestClient(app, headers={TOKEN_HEADER: TOKEN}) as c:
        drill = c.get("/api/drills/next").json()
        good = c.post(f"/api/drills/{drill['id']}/answer", json={"uci": "c6b4"}).json()
        assert good["correct"] is True
        bad = c.post(
            f"/api/drills/{drill['id']}/answer", json={"uci": "f2f3", "first_try": False}
        ).json()
        assert bad["correct"] is False and bad["refutation"][0] == "Qxc6"
