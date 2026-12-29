"""SQLite storage.

Schema changes are applied in order from MIGRATIONS and tracked with
`PRAGMA user_version`, so an older database upgrades in place.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import chess
import platformdirs

from matemortem.analysis import MoveAnalysis

ENV_VAR = "MATEMORTEM_DB"

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE games (
        id            INTEGER PRIMARY KEY,
        content_key   TEXT NOT NULL UNIQUE,
        source        TEXT NOT NULL CHECK (source IN ('chesscom', 'pgn')),
        url           TEXT UNIQUE,
        chesscom_uuid TEXT,
        pgn           TEXT NOT NULL,
        white         TEXT NOT NULL,
        black         TEXT NOT NULL,
        user_color    TEXT NOT NULL CHECK (user_color IN ('white', 'black')),
        played_at     TEXT,
        time_class    TEXT,
        time_control  TEXT,
        result        TEXT,
        imported_at   TEXT NOT NULL,
        status        TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'running', 'done', 'failed')),
        error         TEXT,
        engine        TEXT,
        depth         INTEGER,
        analyzed_at   TEXT
    );
    CREATE INDEX games_status ON games (status);
    CREATE INDEX games_played_at ON games (played_at);

    CREATE TABLE moves (
        game_id         INTEGER NOT NULL REFERENCES games (id) ON DELETE CASCADE,
        ply             INTEGER NOT NULL,
        move_number     INTEGER NOT NULL,
        color           TEXT NOT NULL CHECK (color IN ('white', 'black')),
        san             TEXT NOT NULL,
        uci             TEXT NOT NULL,
        fen_before      TEXT NOT NULL,
        eval_before     TEXT,
        eval_after      TEXT,
        best_pv         TEXT NOT NULL DEFAULT '',
        reply_pv        TEXT NOT NULL DEFAULT '',
        category        TEXT,
        mating_moves    TEXT NOT NULL DEFAULT '',
        material_lost   INTEGER,
        material_missed INTEGER,
        PRIMARY KEY (game_id, ply)
    );
    CREATE INDEX moves_category ON moves (category) WHERE category IS NOT NULL;

    CREATE TABLE fetch_state (
        username      TEXT NOT NULL,
        archive_url   TEXT NOT NULL,
        etag          TEXT,
        last_modified TEXT,
        fetched_at    TEXT NOT NULL,
        PRIMARY KEY (username, archive_url)
    );
    """,
    # 2: drills (mistakes to replay) with Leitner-box scheduling
    """
    CREATE TABLE drills (
        id          INTEGER PRIMARY KEY,
        game_id     INTEGER NOT NULL REFERENCES games (id) ON DELETE CASCADE,
        ply         INTEGER NOT NULL,
        fen         TEXT NOT NULL,
        category    TEXT NOT NULL,
        played_uci  TEXT NOT NULL,
        box         INTEGER NOT NULL DEFAULT 0,
        due_at      TEXT NOT NULL,
        created_at  TEXT NOT NULL,
        last_result TEXT CHECK (last_result IN ('correct', 'wrong')),
        attempts    INTEGER NOT NULL DEFAULT 0,
        correct     INTEGER NOT NULL DEFAULT 0,
        UNIQUE (game_id, ply)
    );
    CREATE INDEX drills_due ON drills (due_at);

    CREATE TABLE drill_attempts (
        id          INTEGER PRIMARY KEY,
        drill_id    INTEGER NOT NULL REFERENCES drills (id) ON DELETE CASCADE,
        answered_at TEXT NOT NULL,
        move_uci    TEXT,
        correct     INTEGER NOT NULL,
        scheduled   INTEGER NOT NULL
    );
    CREATE INDEX drill_attempts_drill ON drill_attempts (drill_id);

    -- Games analyzed before this version get their drills now.
    INSERT INTO drills (game_id, ply, fen, category, played_uci, due_at, created_at)
    SELECT m.game_id, m.ply, m.fen_before, m.category, m.uci,
           strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')
    FROM moves m JOIN games g ON g.id = m.game_id
    WHERE g.status = 'done' AND m.category IS NOT NULL AND m.color = g.user_color;
    """,
    # 3: games from the free board (source local / engine, user_color both)
    # and favourites. SQLite cannot change a CHECK, so the table is rebuilt;
    # migrate() turns foreign keys off around it so moves and drills survive.
    """
    CREATE TABLE games_new (
        id            INTEGER PRIMARY KEY,
        content_key   TEXT NOT NULL UNIQUE,
        source        TEXT NOT NULL CHECK (source IN ('chesscom', 'pgn', 'local', 'engine')),
        url           TEXT UNIQUE,
        chesscom_uuid TEXT,
        pgn           TEXT NOT NULL,
        white         TEXT NOT NULL,
        black         TEXT NOT NULL,
        user_color    TEXT NOT NULL CHECK (user_color IN ('white', 'black', 'both')),
        played_at     TEXT,
        time_class    TEXT,
        time_control  TEXT,
        result        TEXT,
        imported_at   TEXT NOT NULL,
        status        TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'running', 'done', 'failed')),
        error         TEXT,
        engine        TEXT,
        depth         INTEGER,
        analyzed_at   TEXT,
        favorite      INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO games_new (id, content_key, source, url, chesscom_uuid, pgn, white, black,
                           user_color, played_at, time_class, time_control, result,
                           imported_at, status, error, engine, depth, analyzed_at)
    SELECT id, content_key, source, url, chesscom_uuid, pgn, white, black,
           user_color, played_at, time_class, time_control, result,
           imported_at, status, error, engine, depth, analyzed_at
    FROM games;
    DROP TABLE games;
    ALTER TABLE games_new RENAME TO games;
    CREATE INDEX games_status ON games (status);
    CREATE INDEX games_played_at ON games (played_at);
    """,
    # 4: comments written through the MCP server (or later by hand): one per
    # game (ply NULL) and one per move, a new one replacing the old.
    """
    CREATE TABLE comments (
        id         INTEGER PRIMARY KEY,
        game_id    INTEGER NOT NULL REFERENCES games (id) ON DELETE CASCADE,
        ply        INTEGER CHECK (ply IS NULL OR ply >= 0),
        body       TEXT NOT NULL,
        author     TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    -- NULLs are distinct in a UNIQUE constraint, so key the game comment as -1.
    CREATE UNIQUE INDEX comments_target ON comments (game_id, coalesce(ply, -1));
    """,
]

MAX_COMMENT = 4000

# Games played on Matemortem's own board: analyzed, but they make no drills.
LOCAL_SOURCES = ("local", "engine")


def default_path() -> Path:
    env = os.environ.get(ENV_VAR)
    if env:
        return Path(env).expanduser()
    return Path(platformdirs.user_data_dir("Matemortem", appauthor=False)) / "matemortem.db"


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    """Open (and create or upgrade) the database."""
    p = Path(path) if path is not None else default_path()
    if str(p) != ":memory:":
        p.parent.mkdir(parents=True, exist_ok=True)
    # Each connection is used by one request or thread at a time, but a
    # request may start and finish on different threadpool threads.
    conn = sqlite3.connect(p, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(p) != ":memory:":
        # WAL lets the GUI read while the worker writes.
        conn.execute("PRAGMA journal_mode = WAL")
    if str(p) != ":memory:":
        _backup_before_upgrade(conn, p)
    migrate(conn)
    return conn


def _backup_before_upgrade(conn: sqlite3.Connection, path: Path) -> None:
    """Copy an existing database before migrations change it."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if 0 < version < len(MIGRATIONS):
        target = path.with_name(f"{path.name}.v{version}.bak")
        if not target.exists():
            dest = sqlite3.connect(target)
            try:
                conn.backup(dest)
            finally:
                dest.close()


def migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > len(MIGRATIONS):
        raise RuntimeError(
            f"database schema version {version} is newer than this Matemortem "
            f"(supports {len(MIGRATIONS)}); upgrade Matemortem"
        )
    if version == len(MIGRATIONS):
        return
    # Off during migrations so rebuilding a table does not cascade-delete
    # the rows that reference it (the pragma is ignored inside a transaction).
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            # One transaction per migration, so a failure leaves the old version.
            conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
            broken = conn.execute("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise RuntimeError(f"migration {number} broke {len(broken)} references")
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


# --- settings ---------------------------------------------------------------


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


# --- games ------------------------------------------------------------------


def color_name(color: chess.Color | None) -> str:
    """'white', 'black', or 'both' for None (a game against yourself)."""
    if color is None:
        return "both"
    return "white" if color == chess.WHITE else "black"


def parse_color(name: str) -> chess.Color | None:
    if name == "both":
        return None
    return chess.WHITE if name == "white" else chess.BLACK


@dataclass(frozen=True)
class NewGame:
    content_key: str
    source: str
    pgn: str
    white: str
    black: str
    user_color: chess.Color | None  # None: both sides are yours
    url: str | None = None
    chesscom_uuid: str | None = None
    played_at: str | None = None
    time_class: str | None = None
    time_control: str | None = None
    result: str | None = None


def insert_game(conn: sqlite3.Connection, game: NewGame) -> int | None:
    """Insert a game; return its id, or None if it is already stored."""
    with conn:
        cur = conn.execute(
            """
            INSERT INTO games (content_key, source, url, chesscom_uuid, pgn, white, black,
                               user_color, played_at, time_class, time_control, result,
                               imported_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            (
                game.content_key,
                game.source,
                game.url,
                game.chesscom_uuid,
                game.pgn,
                game.white,
                game.black,
                color_name(game.user_color),
                game.played_at,
                game.time_class,
                game.time_control,
                game.result,
                now_utc(),
            ),
        )
    return cur.lastrowid if cur.rowcount == 1 else None


def find_game_id(conn: sqlite3.Connection, content_key: str) -> int | None:
    row = conn.execute("SELECT id FROM games WHERE content_key = ?", (content_key,)).fetchone()
    return row["id"] if row else None


class NotDeletableError(Exception):
    """Only games played on the free board can be deleted (for now)."""


def delete_game(conn: sqlite3.Connection, game_id: int) -> bool:
    """Delete a local game with its moves; False if there is no such game.

    Safe while the worker analyzes it: the worker's next write fails and
    is recorded against a game that no longer exists.
    """
    row = get_game(conn, game_id)
    if row is None:
        return False
    if row["source"] not in LOCAL_SOURCES:
        raise NotDeletableError("only local games can be deleted")
    with conn:
        conn.execute("DELETE FROM games WHERE id = ?", (game_id,))
    return True


def set_favorite(conn: sqlite3.Connection, game_id: int, favorite: bool) -> bool:
    """Star or unstar a game; False if there is no such game."""
    with conn:
        cur = conn.execute("UPDATE games SET favorite = ? WHERE id = ?", (int(favorite), game_id))
    return cur.rowcount == 1


def get_game(conn: sqlite3.Connection, game_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()


def list_games(conn: sqlite3.Connection, status: str | None = None) -> list[sqlite3.Row]:
    sql = """
        SELECT g.*,
               (SELECT count(*) FROM moves m
                WHERE m.game_id = g.id AND m.category IS NOT NULL
                  AND (g.user_color = 'both' OR m.color = g.user_color)) AS mistakes,
               (SELECT count(*) FROM moves m
                WHERE m.game_id = g.id AND m.category IS NOT NULL
                  AND m.color = 'white') AS mistakes_white,
               (SELECT count(*) FROM moves m
                WHERE m.game_id = g.id AND m.category IS NOT NULL
                  AND m.color = 'black') AS mistakes_black
        FROM games g
    """
    args: tuple[str, ...] = ()
    if status is not None:
        sql += " WHERE g.status = ?"
        args = (status,)
    sql += " ORDER BY coalesce(g.played_at, g.imported_at) DESC, g.id DESC"
    return conn.execute(sql, args).fetchall()


GROUPS = ("online", "local", "favorites")
OUTCOMES = ("win", "loss", "draw", "unfinished")
SORTS = ("date", "mistakes_desc", "mistakes_asc")


def outcome(game: sqlite3.Row | dict) -> str:
    """win, loss, draw or unfinished, from the user's side.

    In a game against yourself you are on both sides, so a decisive result
    is neither a win nor a loss: it counts as `decided`.
    """
    result = game["result"]
    if result == "1/2-1/2":
        return "draw"
    if result not in ("1-0", "0-1"):
        return "unfinished"
    if game["user_color"] == "both":
        return "decided"
    won = (result == "1-0") == (game["user_color"] == "white")
    return "win" if won else "loss"


def _matches(game: sqlite3.Row, query: str) -> bool:
    """Match a Matemortem id (12 or #12), a Chess.com game id or link, or a name."""
    q = query.strip().lower()
    if not q:
        return True
    if q.startswith("#") and q[1:].isdigit():
        return game["id"] == int(q[1:])
    url = (game["url"] or "").lower()
    uuid = (game["chesscom_uuid"] or "").lower()
    if q.isdigit():
        return game["id"] == int(q) or url.rstrip("/").endswith("/" + q)
    if "chess.com" in q or "/" in q:
        tail = q.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        return bool(tail) and (url.rstrip("/").endswith("/" + tail) or uuid == tail)
    if uuid and q == uuid:
        return True
    return q in game["white"].lower() or q in game["black"].lower()


def query_games(
    conn: sqlite3.Connection,
    group: str = "online",
    result: str | None = None,
    sort: str = "date",
    query: str = "",
) -> list[sqlite3.Row]:
    """The games list as the GUI shows it: one group, filtered and sorted."""
    rows = list_games(conn)
    if group == "online":
        rows = [r for r in rows if r["source"] not in LOCAL_SOURCES]
    elif group == "local":
        rows = [r for r in rows if r["source"] in LOCAL_SOURCES]
    elif group == "favorites":
        rows = [r for r in rows if r["favorite"]]
    else:
        raise ValueError(f"unknown group {group!r}")
    if result:
        rows = [r for r in rows if outcome(r) == result]
    if query.strip():
        rows = [r for r in rows if _matches(r, query)]
    if sort == "mistakes_desc":
        rows.sort(key=lambda r: -r["mistakes"])  # stable: newest first among equals
    elif sort == "mistakes_asc":
        rows.sort(key=lambda r: r["mistakes"])
    elif sort != "date":
        raise ValueError(f"unknown sort {sort!r}")
    return rows


def next_pending(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """Claim the oldest pending game by marking it running."""
    while True:
        row = conn.execute(
            "SELECT id FROM games WHERE status = 'pending' "
            "ORDER BY coalesce(played_at, imported_at), id LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        with conn:
            # The status check makes the claim safe if another worker got there first.
            claimed = conn.execute(
                "UPDATE games SET status = 'running', error = NULL "
                "WHERE id = ? AND status = 'pending'",
                (row[0],),
            ).rowcount
        if claimed:
            return get_game(conn, row[0])


def reset_running(conn: sqlite3.Connection) -> int:
    """Return interrupted games to the queue. Call when a worker starts."""
    with conn:
        return conn.execute("UPDATE games SET status = 'pending' WHERE status = 'running'").rowcount


def requeue(conn: sqlite3.Connection, game_ids: Iterable[int] | None = None) -> int:
    """Mark games for (re)analysis. None means every failed game."""
    with conn:
        if game_ids is None:
            return conn.execute(
                "UPDATE games SET status = 'pending' WHERE status = 'failed'"
            ).rowcount
        ids = list(game_ids)
        conn.executemany("UPDATE games SET status = 'pending' WHERE id = ?", [(i,) for i in ids])
        return len(ids)


def start_analysis(conn: sqlite3.Connection, game_id: int) -> None:
    """Drop old move rows so a re-run starts clean."""
    with conn:
        conn.execute("DELETE FROM moves WHERE game_id = ?", (game_id,))


def save_move(conn: sqlite3.Connection, game_id: int, m: MoveAnalysis) -> None:
    with conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO moves
                (game_id, ply, move_number, color, san, uci, fen_before, eval_before,
                 eval_after, best_pv, reply_pv, category, mating_moves, material_lost,
                 material_missed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                game_id,
                m.ply,
                m.move_number,
                color_name(m.color),
                m.san,
                m.move.uci(),
                m.fen_before,
                m.before.to_text() if m.before else None,
                m.after.to_text() if m.after else None,
                " ".join(m.best_pv),
                " ".join(m.reply_pv),
                m.category.value if m.category else None,
                " ".join(m.mating_moves),
                m.material_lost,
                m.material_missed,
            ),
        )


def finish_analysis(
    conn: sqlite3.Connection, game_id: int, *, engine: str | None, depth: int | None
) -> None:
    with conn:
        conn.execute(
            "UPDATE games SET status = 'done', error = NULL, engine = ?, depth = ?, "
            "analyzed_at = ? WHERE id = ?",
            (engine, depth, now_utc(), game_id),
        )
        sync_drills(conn, game_id)


def sync_all_drills(conn: sqlite3.Connection) -> None:
    """Re-sync drills for every analyzed game, e.g. ones finished by an older version."""
    with conn:
        for row in conn.execute("SELECT id FROM games WHERE status = 'done'").fetchall():
            sync_drills(conn, row["id"])


def sync_drills(conn: sqlite3.Connection, game_id: int) -> None:
    """Make the game's drills match its current mistakes.

    Drills for moves that are still mistakes keep their schedule (the
    category may change after a deeper analysis); the rest are removed.
    Call inside a transaction.
    """
    mistakes = conn.execute(
        """
        SELECT m.ply, m.fen_before, m.category, m.uci
        FROM moves m JOIN games g ON g.id = m.game_id
        WHERE m.game_id = ? AND m.category IS NOT NULL AND m.color = g.user_color
          AND g.source NOT IN ('local', 'engine')
        """,
        (game_id,),
    ).fetchall()
    plies = [row["ply"] for row in mistakes]
    conn.execute(
        f"DELETE FROM drills WHERE game_id = ? AND ply NOT IN ({','.join('?' * len(plies))})",
        (game_id, *plies),
    )
    now = now_utc()
    for row in mistakes:
        conn.execute(
            """
            INSERT INTO drills (game_id, ply, fen, category, played_uci, due_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (game_id, ply) DO UPDATE SET category = excluded.category
            """,
            (game_id, row["ply"], row["fen_before"], row["category"], row["uci"], now, now),
        )


def fail_analysis(conn: sqlite3.Connection, game_id: int, error: str) -> None:
    with conn:
        conn.execute("UPDATE games SET status = 'failed', error = ? WHERE id = ?", (error, game_id))


def get_moves(conn: sqlite3.Connection, game_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM moves WHERE game_id = ? ORDER BY ply", (game_id,)).fetchall()


# --- comments ---------------------------------------------------------------


class CommentError(ValueError):
    pass


def save_comment(
    conn: sqlite3.Connection,
    game_id: int,
    ply: int | None,
    body: str,
    *,
    author: str = "claude",
) -> sqlite3.Row:
    """Write the comment on a game (ply None) or on one of its moves.

    A comment already there is replaced. Raises CommentError for an unknown
    game, a move the game does not have, or an empty or overlong body.
    """
    body = body.strip()
    if not body:
        raise CommentError("the comment is empty")
    if len(body) > MAX_COMMENT:
        raise CommentError(f"the comment is longer than {MAX_COMMENT} characters")
    if get_game(conn, game_id) is None:
        raise CommentError(f"no game {game_id}")
    if ply is not None:
        count = conn.execute("SELECT count(*) FROM moves WHERE game_id = ?", (game_id,)).fetchone()
        if count[0] == 0:
            raise CommentError(f"game {game_id} is not analyzed yet, so it has no moves to comment")
        if not 0 <= ply < count[0]:
            raise CommentError(f"game {game_id} has plies 0 to {count[0] - 1}, not {ply}")
    now = now_utc()
    with conn:
        conn.execute(
            """
            INSERT INTO comments (game_id, ply, body, author, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (game_id, coalesce(ply, -1))
            DO UPDATE SET body = excluded.body, author = excluded.author,
                          updated_at = excluded.updated_at
            """,
            (game_id, ply, body, author, now, now),
        )
    return conn.execute(
        "SELECT * FROM comments WHERE game_id = ? AND coalesce(ply, -1) = ?",
        (game_id, -1 if ply is None else ply),
    ).fetchone()


def delete_comment(conn: sqlite3.Connection, game_id: int, ply: int | None) -> bool:
    """Remove a comment; False if there was none."""
    with conn:
        cur = conn.execute(
            "DELETE FROM comments WHERE game_id = ? AND coalesce(ply, -1) = ?",
            (game_id, -1 if ply is None else ply),
        )
    return cur.rowcount == 1


def get_comments(conn: sqlite3.Connection, game_id: int) -> list[sqlite3.Row]:
    """A game's comments, the game comment first, then by move."""
    return conn.execute(
        "SELECT * FROM comments WHERE game_id = ? ORDER BY coalesce(ply, -1)", (game_id,)
    ).fetchall()


# --- fetch state ------------------------------------------------------------


def get_fetch_state(
    conn: sqlite3.Connection, username: str, archive_url: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM fetch_state WHERE username = ? AND archive_url = ?",
        (username, archive_url),
    ).fetchone()


def set_fetch_state(
    conn: sqlite3.Connection,
    username: str,
    archive_url: str,
    *,
    etag: str | None,
    last_modified: str | None,
) -> None:
    with conn:
        conn.execute(
            """
            INSERT INTO fetch_state (username, archive_url, etag, last_modified, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (username, archive_url) DO UPDATE SET
                etag = excluded.etag, last_modified = excluded.last_modified,
                fetched_at = excluded.fetched_at
            """,
            (username, archive_url, etag, last_modified, now_utc()),
        )


def fetched_archives(conn: sqlite3.Connection, username: str) -> set[str]:
    rows = conn.execute("SELECT archive_url FROM fetch_state WHERE username = ?", (username,))
    return {r[0] for r in rows}
