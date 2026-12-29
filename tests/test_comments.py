"""Comments on games and moves (schema v4)."""

import sqlite3

import pytest

from matemortem import db, drills


def test_upgrade_from_v3_adds_comments_and_backs_up(tmp_path):
    path = tmp_path / "v3.db"
    raw = sqlite3.connect(path)
    for number, script in enumerate(db.MIGRATIONS[:3], start=1):
        raw.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
    raw.execute(
        "INSERT INTO games (id, content_key, source, pgn, white, black, user_color, "
        "imported_at, status) VALUES (3, 'k', 'pgn', '1. e4 *', 'a', 'b', 'white', 'now', 'done')"
    )
    raw.commit()
    raw.close()
    conn = db.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) == 4
    db.save_comment(conn, 3, None, "Fine game.")
    assert [r["body"] for r in db.get_comments(conn, 3)] == ["Fine game."]
    conn.close()
    assert (tmp_path / "v3.db.v3.bak").exists()


def test_a_new_comment_replaces_the_old_one(stored_games):
    c = stored_games
    first = db.save_comment(c, 1, 4, "  Look at the knight.  ")
    assert first["body"] == "Look at the knight." and first["author"] == "claude"
    again = db.save_comment(c, 1, 4, "Look at the bishop.")
    assert again["id"] == first["id"] and again["created_at"] == first["created_at"]
    db.save_comment(c, 1, None, "Overall: watch for mates.")
    db.save_comment(c, 1, None, "Overall: much better.")
    rows = db.get_comments(c, 1)
    assert [(r["ply"], r["body"]) for r in rows] == [
        (None, "Overall: much better."),
        (4, "Look at the bishop."),
    ]


def test_delete_comment(stored_games):
    c = stored_games
    db.save_comment(c, 1, 0, "x")
    assert db.delete_comment(c, 1, 0) is True
    assert db.delete_comment(c, 1, 0) is False
    assert db.get_comments(c, 1) == []


def test_comments_go_with_their_game(stored_games):
    c = stored_games
    db.save_comment(c, 2, None, "x")
    with c:
        c.execute("DELETE FROM games WHERE id = 2")
    assert c.execute("SELECT count(*) FROM comments").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("game_id", "ply", "body", "message"),
    [
        (99, None, "x", "no game 99"),
        (1, None, "   ", "empty"),
        (1, None, "x" * (db.MAX_COMMENT + 1), "longer than"),
        (1, -1, "x", "not -1"),
        (1, 10_000, "x", "not 10000"),
    ],
)
def test_bad_comments_are_refused(stored_games, game_id, ply, body, message):
    with pytest.raises(db.CommentError, match=message):
        db.save_comment(stored_games, game_id, ply, body)


def test_unanalyzed_games_take_only_a_game_comment(stored_games):
    c = stored_games
    with c:
        c.execute(
            "INSERT INTO games (id, content_key, source, pgn, white, black, user_color, "
            "imported_at) VALUES (5, 'p', 'pgn', '1. e4 *', 'a', 'b', 'white', 'now')"
        )
    with pytest.raises(db.CommentError, match="not analyzed"):
        db.save_comment(c, 5, 0, "x")
    assert db.save_comment(c, 5, None, "Waiting for the engine.")["ply"] is None


def test_comments_through_the_web_api(stored_games, tmp_path):
    from fastapi.testclient import TestClient

    from matemortem.web.app import TOKEN_HEADER, create_app

    db.save_comment(stored_games, 1, None, "Game comment.")
    drill = stored_games.execute("SELECT * FROM drills WHERE game_id = 1 LIMIT 1").fetchone()
    db.save_comment(stored_games, 1, drill["ply"], "Check every check.")
    app = create_app(
        tmp_path / "stored.db",
        token="t",
        use_engine=False,
        start_worker=False,
        extra_hosts={"testserver"},
    )
    with TestClient(app, headers={TOKEN_HEADER: "t"}) as client:
        game = client.get("/api/games/1").json()
        assert [(c["ply"], c["body"]) for c in game["comments"]] == [
            (None, "Game comment."),
            (drill["ply"], "Check every check."),
        ]
        # A drill made from the move carries its comment, for after the answer.
        ctx = client.get("/api/drills/next", params={"exclude": ""}).json()["context"]
        assert set(ctx) >= {"comment"}
        assert drills.drill_context(stored_games, drill)["comment"] == "Check every check."
        assert client.delete(f"/api/games/1/comments?ply={drill['ply']}").status_code == 204
        assert client.delete(f"/api/games/1/comments?ply={drill['ply']}").status_code == 404
        assert client.delete("/api/games/1/comments").status_code == 204
        assert client.get("/api/games/1").json()["comments"] == []
