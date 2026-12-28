import io

import chess
import chess.pgn

from matemortem.importer import content_key, parse_pgn_text
from tests.conftest import FIXTURES, load_game

CHESSCOM_PGN = """[Event "Live Chess"]
[Site "Chess.com"]
[Date "2026.11.03"]
[White "SomeUser"]
[Black "Rival"]
[Result "1-0"]
[UTCDate "2026.11.03"]
[UTCTime "21:05:07"]
[TimeControl "600"]
[Link "https://www.chess.com/game/live/5c6ab08b-d799-11f1-bf9c-42cc0801000f"]

1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6 4. Qxf7# 1-0
"""


def test_multiple_games_in_one_paste():
    text = "\n\n".join((FIXTURES / f"game{i}.pgn").read_text() for i in (1, 2, 3))
    parsed = list(parse_pgn_text(text, username="Me"))
    assert [p.error for p in parsed] == [None, None, None]
    assert [p.game.user_color for p in parsed] == [chess.BLACK, chess.BLACK, chess.WHITE]


def test_username_match_ignores_case():
    (p,) = parse_pgn_text(CHESSCOM_PGN, username="someuser")
    assert p.game.user_color == chess.WHITE


def test_chesscom_headers_are_read():
    (p,) = parse_pgn_text(CHESSCOM_PGN, username="someuser")
    g = p.game
    assert g.played_at == "2026-11-03T21:05:07+00:00"
    assert g.chesscom_uuid == "5c6ab08b-d799-11f1-bf9c-42cc0801000f"
    assert (g.time_control, g.result, g.source) == ("600", "1-0", "pgn")


def test_unknown_side_is_reported_not_raised():
    (p,) = parse_pgn_text(CHESSCOM_PGN, username="stranger")
    assert p.game is None and "neither White nor Black" in p.error
    (p,) = parse_pgn_text(CHESSCOM_PGN)
    assert "--color" in p.error


def test_variants_and_empty_games_are_rejected():
    variant = CHESSCOM_PGN.replace('[Result "1-0"]', '[Result "1-0"]\n[Variant "Chess960"]')
    (p,) = parse_pgn_text(variant, color=chess.WHITE)
    assert "not standard" in p.error
    (p,) = parse_pgn_text('[White "a"]\n[Black "b"]\n\n*', color=chess.WHITE)
    assert p.error == "no moves"


def test_illegal_move_is_reported():
    (p,) = parse_pgn_text("1. e4 e5 2. Ke3 *", color=chess.WHITE)
    assert p.game is None and "PGN error" in p.error


def test_byte_order_mark_is_ignored():
    (p,) = parse_pgn_text("﻿" + CHESSCOM_PGN, username="someuser")
    assert p.error is None


def test_content_key_ignores_comments_and_extra_tags():
    plain = load_game("game2")
    noisy = chess.pgn.read_game(
        io.StringIO(
            (FIXTURES / "game2.pgn")
            .read_text()
            .replace('[Result "1-0"]', '[Result "1-0"]\n[Annotator "x"]')
            .replace("1. e4", "1. e4 { best by test }")
        )
    )
    assert content_key(plain) == content_key(noisy)


def test_content_key_differs_between_games():
    assert content_key(load_game("game1")) != content_key(load_game("game2"))
