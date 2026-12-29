"""Weakness statistics."""

import chess
import pytest

from matemortem import db, drills
from matemortem.stats import Scope, game_phase, piece_material, weakness_stats


def _cat(stats, name):
    return next(c for c in stats["by_category"] if c["category"] == name)


def test_phases():
    assert piece_material(chess.Board()) == 62
    assert game_phase(chess.STARTING_FEN, 5) == "opening"
    assert game_phase(chess.STARTING_FEN, 11) == "middlegame"
    # Rook and bishop each: an endgame even early on.
    assert game_phase("4k3/3r1b2/8/8/8/8/3R1B2/4K3 w - - 0 1", 8) == "endgame"
    # Queens and a rook each are still a middlegame.
    assert game_phase("3qk3/3r4/8/8/8/8/3R4/3QK3 w - - 0 30", 30) == "middlegame"


def test_counts_only_your_moves(stored_games):
    s = weakness_stats(stored_games)
    assert s["games"] == 2 and s["outcomes"] == {"loss": 1, "win": 1}
    assert s["mistakes"] == 5 and s["mistakes_per_game"] == 2.5
    assert _cat(s, "missed_mate_in_1")["count"] == 4
    assert _cat(s, "allowed_mate_in_1")["share"] == 0.2
    assert sum(p["moves"] for p in s["by_phase"]) == s["user_moves"]
    assert sum(p["mistakes"] for p in s["by_phase"]) == 5
    # An opponent's mistake is not yours; in a game against yourself it is.
    c = stored_games
    with c:
        c.execute(
            "UPDATE moves SET category = 'hung_material' WHERE game_id = 1 AND ply = 0"
        )  # game 1: you are Black, ply 0 is White's
    assert weakness_stats(c)["mistakes"] == 5
    with c:
        c.execute("UPDATE games SET user_color = 'both' WHERE id = 1")
    both = weakness_stats(c)
    assert both["mistakes"] == 6 and _cat(both, "hung_material")["count"] == 1
    assert both["user_moves"] > s["user_moves"]


def test_scope_by_date_and_time_class(stored_games):
    c = stored_games
    with c:
        c.execute(
            "UPDATE games SET played_at = ?, time_class = ? WHERE id = ?",
            ("2026-03-15T10:00:00+00:00", "blitz", 1),
        )
        c.execute(
            "UPDATE games SET played_at = ?, time_class = ? WHERE id = ?",
            ("2026-05-02T10:00:00+00:00", "rapid", 2),
        )
    s = weakness_stats(c)
    assert [m["month"] for m in s["by_month"]] == ["2026-03", "2026-05"]
    assert [t["time_class"] for t in s["by_time_class"]] == ["blitz", "rapid"]
    assert weakness_stats(c, Scope(until="2026-03"))["games"] == 1
    assert weakness_stats(c, Scope(since="2026-04"))["games"] == 1
    assert weakness_stats(c, Scope(since="2026-03-15", until="2026-05"))["games"] == 2
    assert weakness_stats(c, Scope(time_class="rapid"))["by_month"][0]["month"] == "2026-05"
    assert weakness_stats(c, Scope(time_class="bullet"))["games"] == 0


@pytest.mark.parametrize("source", ["local", "engine"])
def test_local_games_only_on_request(stored_games, source):
    c = stored_games
    with c:
        c.execute("UPDATE games SET source = ? WHERE id = 2", (source,))
    assert weakness_stats(c)["games"] == 1
    assert weakness_stats(c, Scope(include_local=True))["games"] == 2


def test_unanalyzed_games_do_not_count(stored_games):
    with stored_games:
        stored_games.execute("UPDATE games SET status = 'pending' WHERE id = 1")
    assert weakness_stats(stored_games)["games"] == 1


def test_drill_results(stored_games):
    c = stored_games
    drill = c.execute("SELECT * FROM drills WHERE category = 'missed_mate_in_1' LIMIT 1").fetchone()
    drills.record_attempt(c, drill, None, False, scheduled=True)
    drill = drills.get_drill(c, drill["id"])
    drills.record_attempt(c, drill, None, False, scheduled=True)
    s = weakness_stats(c)["drills"]
    mate1 = next(x for x in s["by_category"] if x["category"] == "missed_mate_in_1")
    assert mate1 == {
        "category": "missed_mate_in_1",
        "drills": 4,
        "attempts": 2,
        "correct": 0,
        "accuracy": 0.0,
    }
    assert s["most_missed"][0]["drill_id"] == drill["id"] and s["most_missed"][0]["wrong"] == 2
    other = next(x for x in s["by_category"] if x["category"] == "hung_material")
    assert other["accuracy"] is None


def test_empty_database(tmp_path):
    s = weakness_stats(db.connect(tmp_path / "e.db"))
    assert s["games"] == 0 and s["mistakes_per_game"] == 0.0 and s["by_month"] == []
