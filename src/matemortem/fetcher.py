"""Download a player's games from Chess.com into the database."""

from __future__ import annotations

import io
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

import chess.pgn

from matemortem import db
from matemortem.chesscom import ChessComClient
from matemortem.importer import GameImportError, to_new_game


@dataclass
class FetchReport:
    months_checked: int = 0
    months_unchanged: int = 0
    added: int = 0
    duplicates: int = 0
    skipped: dict[str, int] = field(default_factory=dict)  # reason -> count

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


def select_archives(
    archives: list[str], already_fetched: set[str], *, months: int, everything: bool
) -> list[str]:
    """Which monthly archives to request, oldest first.

    - `everything`: all of them (unchanged months cost only a 304).
    - First fetch: the last `months` months.
    - Later fetches: from the newest month fetched before (it may have new
      games) up to now.
    """
    ordered = sorted(archives)
    if everything:
        return ordered
    seen = [a for a in ordered if a in already_fetched]
    if seen:
        return [a for a in ordered if a >= seen[-1]]
    return ordered[-months:] if months > 0 else []


def import_api_game(
    conn: sqlite3.Connection, raw: dict, username: str, report: FetchReport
) -> int | None:
    if raw.get("rules") != "chess":
        report.skip(f"variant {raw.get('rules')}")
        return None
    game = chess.pgn.read_game(io.StringIO(raw.get("pgn", "")))
    if game is None:
        report.skip("no PGN")
        return None
    try:
        new = to_new_game(
            game,
            source="chesscom",
            username=username,
            url=raw.get("url"),
            chesscom_uuid=raw.get("uuid"),
            time_class=raw.get("time_class"),
        )
    except GameImportError as exc:
        report.skip(str(exc))
        return None
    game_id = db.insert_game(conn, new)
    if game_id is None:
        report.duplicates += 1
    else:
        report.added += 1
    return game_id


def fetch_games(
    conn: sqlite3.Connection,
    client: ChessComClient,
    username: str,
    *,
    months: int = 3,
    everything: bool = False,
    on_month: Callable[[str, int], None] | None = None,
) -> FetchReport:
    """Fetch new games for `username`. Requests go out one at a time."""
    key = username.lower()
    report = FetchReport()
    archives = client.archives(username)
    chosen = select_archives(
        archives, db.fetched_archives(conn, key), months=months, everything=everything
    )
    for url in chosen:
        state = db.get_fetch_state(conn, key, url)
        resp = client.month(
            url,
            etag=state["etag"] if state else None,
            last_modified=state["last_modified"] if state else None,
        )
        report.months_checked += 1
        if resp.not_modified:
            report.months_unchanged += 1
        else:
            for raw in resp.games:
                import_api_game(conn, raw, username, report)
        db.set_fetch_state(conn, key, url, etag=resp.etag, last_modified=resp.last_modified)
        if on_month is not None:
            on_month(url, len(resp.games))
    return report
