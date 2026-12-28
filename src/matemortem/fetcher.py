"""Download a player's games from Chess.com into the database."""

from __future__ import annotations

import io
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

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


def _archive_month(url: str) -> tuple[int, int] | None:
    """(year, month) from an archive URL ending in /YYYY/MM."""
    parts = url.rstrip("/").split("/")
    try:
        return int(parts[-2]), int(parts[-1])
    except (IndexError, ValueError):
        return None


def select_archives(
    archives: list[str],
    already_fetched: set[str],
    *,
    months: int,
    everything: bool,
    today: date | None = None,
) -> list[str]:
    """Which monthly archives to request, oldest first.

    - `everything`: all of them (unchanged months cost only a 304).
    - First fetch: archives from the last `months` calendar months,
      counting the current month.
    - Later fetches: from the newest month fetched before (it may have new
      games) up to now.
    """
    ordered = sorted(archives, key=lambda a: _archive_month(a) or (0, 0))
    if everything:
        return ordered
    seen = [a for a in ordered if a in already_fetched]
    if seen:
        newest = _archive_month(seen[-1]) or (0, 0)
        return [a for a in ordered if (_archive_month(a) or (0, 0)) >= newest]
    if months <= 0:
        return []
    today = today or datetime.now(timezone.utc).date()
    index = today.year * 12 + today.month - 1 - (months - 1)
    cutoff = (index // 12, index % 12 + 1)
    return [a for a in ordered if (_archive_month(a) or (0, 0)) >= cutoff]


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
    today: date | None = None,
    on_month: Callable[[str, int], None] | None = None,
) -> FetchReport:
    """Fetch new games for `username`. Requests go out one at a time."""
    key = username.lower()
    report = FetchReport()
    archives = client.archives(username)
    chosen = select_archives(
        archives,
        db.fetched_archives(conn, key),
        months=months,
        everything=everything,
        today=today,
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
