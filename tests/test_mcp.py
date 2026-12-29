"""The MCP server, driven by the SDK's in-process client."""

import asyncio
import json
import os
import sys

import chess
import pytest
from mcp import Client, StdioServerParameters

from matemortem import db, drills
from matemortem.mcp_server import CATEGORY_MEANING, build_server


def call(server, tool, **arguments):
    """(is_error, payload): the structured result, or the error text."""

    async def go():
        async with Client(server) as c:
            return await c.call_tool(tool, arguments)

    r = asyncio.run(go())
    if r.is_error:
        return True, r.content[0].text
    return False, r.structured_content


@pytest.fixture
def server(stored_games, tmp_path):
    return build_server(tmp_path / "stored.db", use_engine=False)


def ok(server, tool, **arguments):
    err, payload = call(server, tool, **arguments)
    assert not err, payload
    return payload


def test_tools_and_prompts_are_listed(server):
    async def go():
        async with Client(server) as c:
            return await c.list_tools(), await c.list_prompts()

    tools, prompts = asyncio.run(go())
    names = {t.name for t in tools.tools}
    assert names == {
        "list_games", "get_game", "weakness_stats", "get_drills",
        "describe_position", "evaluate", "save_comment", "delete_comment",
    }  # fmt: skip
    readers = {t.name for t in tools.tools if t.annotations and t.annotations.read_only_hint}
    assert "save_comment" not in readers and "get_game" in readers
    assert {p.name for p in prompts.prompts} == {"review_game", "weakness_report"}
    for t in tools.tools:
        assert t.description and len(t.description) > 30, t.name


def test_list_and_search_games(server):
    out = ok(server, "list_games")
    assert out["total"] == 2
    g = out["games"][0]
    assert {"game_id", "white", "black", "outcome", "user_mistakes"} <= g.keys()
    worst = ok(server, "list_games", sort="mistakes_desc", limit=1)["games"]
    assert len(worst) == 1 and worst[0]["user_mistakes"] == max(
        x["user_mistakes"] for x in out["games"]
    )
    assert ok(server, "list_games", group="local")["total"] == 0
    err, msg = call(server, "list_games", group="nonsense")
    assert err


def test_get_game_gives_the_users_mistakes(server):
    out = ok(server, "get_game", game_id=1)
    assert out["total_plies"] > 0 and out["comments"] == []
    mistakes = out["user_mistakes"]
    assert mistakes and all(m["by_user"] and m["category"] for m in mistakes)
    m = mistakes[0]
    assert m["category_meaning"] == CATEGORY_MEANING[m["category"]]
    assert m["label"].split()[-1] == m["san"] and m["fen_before"]
    if m["category"] == "missed_mate_in_1":
        # The mates are worked out exactly, so describe_position agrees.
        facts = ok(server, "describe_position", fen=m["fen_before"])
        assert set(m["mating_moves"]) == set(facts["mates_in_one"])

    full = ok(server, "get_game", game_id=1, all_moves=True)
    assert len(full["moves"]) == full["total_plies"] and "pgn" in full
    assert {m["color"] for m in full["moves"]} == {"white", "black"}


def test_unknown_game(server):
    err, msg = call(server, "get_game", game_id=99)
    assert err and "no game 99" in msg


def test_comments_round_trip(server, stored_games):
    first = ok(server, "get_game", game_id=1)["user_mistakes"][0]
    ok(server, "save_comment", game_id=1, comment="Look for checks first.")
    saved = ok(server, "save_comment", game_id=1, ply=first["ply"], comment="Qh7 was mate.")
    assert saved["saved"]["ply"] == first["ply"] and saved["saved"]["author"] == "claude"
    ok(server, "save_comment", game_id=1, ply=first["ply"], comment="Qh7# was mate.")
    comments = ok(server, "get_game", game_id=1)["comments"]
    assert [(c["ply"], c["comment"]) for c in comments] == [
        (None, "Look for checks first."),
        (first["ply"], "Qh7# was mate."),
    ]
    # The GUI reads the same rows.
    assert len(db.get_comments(stored_games, 1)) == 2
    assert ok(server, "delete_comment", game_id=1, ply=first["ply"]) == {"deleted": True}
    assert ok(server, "delete_comment", game_id=1, ply=first["ply"]) == {"deleted": False}
    err, msg = call(server, "save_comment", game_id=1, ply=5000, comment="x")
    assert err and "plies" in msg
    err, msg = call(server, "save_comment", game_id=1, comment=" ")
    assert err and "empty" in msg


def test_weakness_stats(server):
    out = ok(server, "weakness_stats")
    assert out["games"] == 2 and out["mistakes"] == 5
    assert out["category_meaning"] == CATEGORY_MEANING
    assert ok(server, "weakness_stats", since="2999")["games"] == 0


def test_drills(server, stored_games):
    d = stored_games.execute("SELECT * FROM drills ORDER BY id LIMIT 1").fetchone()
    drills.record_attempt(stored_games, d, "a2a3", False, scheduled=True)
    out = ok(server, "get_drills")["drills"]
    assert out[0]["drill_id"] == d["id"] and out[0]["recent_answers"][0]["correct"] is False
    assert out[0]["move_played"]
    assert ok(server, "get_drills", category="hung_material")["drills"] == []
    err, msg = call(server, "get_drills", category="nonsense")
    assert err and "unknown category" in msg


def test_describe_position_errors(server):
    err, msg = call(server, "describe_position", fen="nonsense")
    assert err


def test_evaluate_without_engine(server):
    err, msg = call(server, "evaluate", fen=chess.STARTING_FEN)
    assert err and "engine is turned off" in msg


@pytest.mark.engine
def test_evaluate_with_engine(stored_games, tmp_path, engine):
    server = build_server(tmp_path / "stored.db")
    fen = "6k1/3p1ppp/8/8/8/8/3q1PPP/R5K1 w - - 0 1"  # Ra8 mates; else Black wins
    out = ok(server, "evaluate", fen=fen, depth=10)
    assert out["best_line"][0] == "Ra8#" and out["side_to_move"] == "white"
    out = ok(server, "evaluate", fen=fen, move="a1b1", depth=10)
    assert out["move"]["san"] == "Rb1" and out["move"]["grade"] == "blunder"
    out = ok(server, "evaluate", fen=fen, move="Ra8#", depth=10)
    assert out["move"]["grade"] == "best"
    err, msg = call(server, "evaluate", fen=fen, move="Qh5")
    assert err


def test_prompts_name_the_tools(server):
    async def go():
        async with Client(server) as c:
            return await c.get_prompt("review_game", {"game_id": "1"})

    text = json.dumps(asyncio.run(go()).model_dump())
    assert "get_game" in text and "save_comment" in text


def test_runs_over_stdio(stored_games, tmp_path):
    # The real command in a subprocess: anything else printed on stdout
    # would break the protocol.
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "matemortem", "--db", str(tmp_path / "stored.db"), "mcp", "--no-engine"],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )

    async def go():
        async with Client(params) as c:
            return await c.call_tool("list_games", {})

    r = asyncio.run(go())
    assert not r.is_error and r.structured_content["total"] == 2
