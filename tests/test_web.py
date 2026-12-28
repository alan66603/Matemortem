"""Local web API. The worker runs without an engine here."""

import pytest
from fastapi.testclient import TestClient

from matemortem import db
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
    resp = client.get("/api/status", headers={"Origin": "http://127.0.0.1:8765"})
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
