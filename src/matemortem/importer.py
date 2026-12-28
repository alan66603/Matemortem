"""Turn PGN text into games ready for the database.

The same game can arrive twice: fetched from Chess.com and pasted as PGN.
The API's `url` uses a numeric id while the PGN's [Link] tag uses a UUID, so
URLs cannot match the two. Games are deduplicated by a content key instead:
players, UTC start time and the moves themselves.
"""

from __future__ import annotations

import hashlib
import io
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone

import chess
import chess.pgn

from matemortem.db import NewGame

STANDARD_VARIANTS = {"", "standard", "chess"}
_CHESSCOM_LINK = re.compile(r"^https://www\.chess\.com/game/(?:live|daily)/([0-9a-f-]{36})$")


class GameImportError(ValueError):
    """A game that cannot be imported. The message says why."""


def content_key(game: chess.pgn.Game) -> str:
    h = game.headers
    date = h.get("UTCDate") or h.get("Date", "")
    time = h.get("UTCTime") or h.get("StartTime", "")
    parts = [
        h.get("White", "").casefold(),
        h.get("Black", "").casefold(),
        date,
        time,
        game.board().fen() if "FEN" in h else "",
        " ".join(m.uci() for m in game.mainline_moves()),
    ]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def played_at(game: chess.pgn.Game) -> str | None:
    """ISO 8601 start time from the PGN headers, as precise as they allow."""
    h = game.headers
    date = h.get("UTCDate") or h.get("Date")
    if not date or "?" in date:
        return None
    iso = date.replace(".", "-")
    time = h.get("UTCTime")
    if time and "?" not in time:
        return f"{iso}T{time}+00:00"
    return iso


def user_color(
    game: chess.pgn.Game, username: str | None, color: chess.Color | None
) -> chess.Color:
    if color is not None:
        return color
    if username:
        name = username.casefold()
        if game.headers.get("White", "").casefold() == name:
            return chess.WHITE
        if game.headers.get("Black", "").casefold() == name:
            return chess.BLACK
        raise GameImportError(f"{username!r} is neither White nor Black")
    raise GameImportError("cannot tell which side you played: set a username or give --color")


def _check_playable(game: chess.pgn.Game) -> None:
    if game.errors:
        raise GameImportError(f"PGN error: {game.errors[0]}")
    variant = game.headers.get("Variant", "").casefold()
    if variant not in STANDARD_VARIANTS:
        raise GameImportError(f"not standard chess (Variant {game.headers['Variant']!r})")
    if game.next() is None:
        raise GameImportError("no moves")


def to_new_game(
    game: chess.pgn.Game,
    *,
    source: str,
    username: str | None = None,
    color: chess.Color | None = None,
    url: str | None = None,
    chesscom_uuid: str | None = None,
    time_class: str | None = None,
) -> NewGame:
    _check_playable(game)
    h = game.headers
    if chesscom_uuid is None:
        # Chess.com PGN downloads carry the game UUID in the Link tag.
        link = _CHESSCOM_LINK.match(h.get("Link", ""))
        chesscom_uuid = link.group(1) if link else None
    exporter = chess.pgn.StringExporter(headers=True, variations=False, comments=False)
    return NewGame(
        content_key=content_key(game),
        source=source,
        pgn=game.accept(exporter),
        white=h.get("White", "?"),
        black=h.get("Black", "?"),
        user_color=user_color(game, username, color),
        url=url,
        chesscom_uuid=chesscom_uuid,
        played_at=played_at(game),
        time_class=time_class,
        time_control=h.get("TimeControl"),
        result=h.get("Result"),
    )


@dataclass(frozen=True)
class ParsedGame:
    index: int  # 1-based position in the input
    game: NewGame | None
    error: str | None = None

    @property
    def label(self) -> str:
        if self.game is None:
            return f"game {self.index}"
        return f"game {self.index} ({self.game.white} vs {self.game.black})"


def parse_pgn_text(
    text: str, *, username: str | None = None, color: chess.Color | None = None
) -> Iterator[ParsedGame]:
    """Parse every game in `text`. Bad games are reported, not raised."""
    stream = io.StringIO(text.lstrip("﻿"))
    index = 0
    while True:
        game = chess.pgn.read_game(stream)
        if game is None:
            return
        index += 1
        try:
            yield ParsedGame(index, to_new_game(game, source="pgn", username=username, color=color))
        except GameImportError as exc:
            yield ParsedGame(index, None, str(exc))


MAX_FREE_PLIES = 1000


def free_board_game(
    start_fen: str,
    moves: list[str],
    *,
    user_color: chess.Color | None,
    level: int | None,
    uid: str,
    when: datetime | None = None,
) -> NewGame:
    """A game played on Matemortem's free board, ready to store and analyze.

    `user_color=None` means you played both sides; `level` is the engine's
    strength when you played against it. `uid` names the board's game, so
    sending the same moves twice is a duplicate while playing on and sending
    again stores the longer game too. Unfinished games are allowed.
    """
    if not uid or len(uid) > 100:
        raise GameImportError("missing or overlong game uid")
    if len(moves) > MAX_FREE_PLIES:
        raise GameImportError(f"more than {MAX_FREE_PLIES} moves")
    try:
        board = chess.Board(start_fen)
    except ValueError as e:
        raise GameImportError(f"bad start position: {e}") from None
    if not board.is_valid():
        raise GameImportError("start position is not legal")
    start = board.copy()
    for i, san in enumerate(moves):
        try:
            board.push_san(san)
        except ValueError:
            raise GameImportError(f"move {i + 1} ({san}) is not legal") from None
    if not moves:
        raise GameImportError("no moves")

    when = when or datetime.now(timezone.utc)
    if level is None:
        source, white, black = "local", "Me", "Me"
    else:
        source = "engine"
        engine = f"Stockfish level {level}"
        white, black = ("Me", engine) if user_color == chess.WHITE else (engine, "Me")
    outcome = board.outcome(claim_draw=True)
    result = outcome.result() if outcome else "*"

    game = chess.pgn.Game.from_board(board)
    game.headers.update(
        {
            "Event": "Matemortem free board" if level is None else "Matemortem vs engine",
            "Site": "Matemortem",
            "Date": when.strftime("%Y.%m.%d"),
            "UTCDate": when.strftime("%Y.%m.%d"),
            "UTCTime": when.strftime("%H:%M:%S"),
            "White": white,
            "Black": black,
            "Result": result,
        }
    )
    key_parts = ["free", uid, start.fen(), " ".join(m.uci() for m in board.move_stack)]
    return NewGame(
        content_key=hashlib.sha256("\n".join(key_parts).encode()).hexdigest(),
        source=source,
        pgn=str(game),
        white=white,
        black=black,
        user_color=user_color,
        played_at=when.isoformat(timespec="seconds"),
        result=result,
    )
