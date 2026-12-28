"""Chess.com published-data API client.

Checked against live responses (2026-12):

- GET /pub/player/{username}/games/archives -> {"archives": [month urls, oldest first]}
- GET /pub/player/{username}/games/{YYYY}/{MM} -> {"games": [...]}
- The username in the path must be lower case; other casing gets a 301.
- An unknown player gets 404 with {"code": 0, "message": "..."}.
- Responses carry ETag and Last-Modified; a conditional request returns 304.
- Each game has url, pgn, time_control, time_class, rules, end_time, uuid,
  white/black {username, rating, result}; eco, accuracies, tournament and
  start_time are sometimes missing. `rules` includes variants like "chess960".
- The game `url` uses a numeric id; the PGN's [Link] tag uses `uuid`.

Requests are sent one at a time, as the API asks; 429 and 5xx are retried
with backoff.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from matemortem import __version__

BASE_URL = "https://api.chess.com/pub"
DEFAULT_USER_AGENT = f"Matemortem/{__version__}"


class ChessComError(RuntimeError):
    pass


class PlayerNotFoundError(ChessComError):
    pass


@dataclass(frozen=True)
class MonthResponse:
    games: list[dict[str, Any]] = field(default_factory=list)
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False


def user_agent(contact: str | None = None) -> str:
    return f"{DEFAULT_USER_AGENT} ({contact})" if contact else DEFAULT_USER_AGENT


class ChessComClient:
    def __init__(
        self,
        *,
        contact: str | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = 5,
        max_backoff: float = 60.0,
        timeout: float = 30.0,
    ) -> None:
        self._client = httpx.Client(
            base_url=BASE_URL,
            headers={"User-Agent": user_agent(contact), "Accept": "application/json"},
            transport=transport,
            timeout=timeout,
            follow_redirects=True,
        )
        self._sleep = sleep
        self._max_retries = max_retries
        self._max_backoff = max_backoff

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ChessComClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        attempt = 0
        while True:
            try:
                resp = self._client.get(url, headers=headers)
            except httpx.TransportError as exc:
                if attempt >= self._max_retries:
                    raise ChessComError(f"network error for {url}: {exc}") from exc
                resp = None
            if resp is not None and resp.status_code != 429 and resp.status_code < 500:
                return resp
            if attempt >= self._max_retries:
                assert resp is not None
                raise ChessComError(f"{url}: HTTP {resp.status_code} after {attempt} retries")
            self._sleep(self._backoff(resp, attempt))
            attempt += 1

    def _backoff(self, resp: httpx.Response | None, attempt: int) -> float:
        if resp is not None:
            retry_after = resp.headers.get("Retry-After", "")
            if retry_after.isdigit():
                return min(float(retry_after), self._max_backoff)
        return min(2.0**attempt, self._max_backoff)

    def archives(self, username: str) -> list[str]:
        """Monthly archive URLs for `username`, oldest first."""
        resp = self._get(f"/player/{username.lower()}/games/archives")
        if resp.status_code == 404:
            raise PlayerNotFoundError(f"Chess.com player {username!r} not found")
        if resp.status_code != 200:
            raise ChessComError(f"archives for {username!r}: HTTP {resp.status_code}")
        return list(resp.json().get("archives", []))

    def month(
        self, archive_url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> MonthResponse:
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        resp = self._get(archive_url, headers=headers)
        if resp.status_code == 304:
            return MonthResponse(etag=etag, last_modified=last_modified, not_modified=True)
        if resp.status_code != 200:
            raise ChessComError(f"{archive_url}: HTTP {resp.status_code}")
        return MonthResponse(
            games=list(resp.json().get("games", [])),
            etag=resp.headers.get("ETag"),
            last_modified=resp.headers.get("Last-Modified"),
        )
