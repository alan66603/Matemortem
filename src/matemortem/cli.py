"""Command-line interface.

matemortem analyze game.pgn --color white     one-off analysis, no database
matemortem config set username <name>
matemortem fetch [--months N | --all]         Chess.com -> database
matemortem import game.pgn | -                PGN file or paste -> database
matemortem worker                             analyze queued games
matemortem games                              list stored games
matemortem show <id>                          mistakes of one stored game
"""

from __future__ import annotations

import argparse
import io
import os
import sqlite3
import sys
from collections.abc import Sequence

import chess
import chess.engine
import chess.pgn

from matemortem import db
from matemortem.analysis import Thresholds, iter_analysis
from matemortem.chesscom import ChessComClient, ChessComError
from matemortem.engine import Evaluation, StockfishNotFoundError, open_engine
from matemortem.fetcher import fetch_games
from matemortem.importer import parse_pgn_text
from matemortem.models import Category
from matemortem.worker import WorkerBusyError, WorkerLock, run_worker

LABELS = {
    Category.MISSED_MATE_IN_1: "missed mate in 1",
    Category.ALLOWED_MATE_IN_1: "allowed mate in 1",
    Category.ALLOWED_SHORT_MATE: "allowed a short mate",
    Category.MISSED_SHORT_MATE: "missed a short mate",
    Category.HUNG_MATERIAL: "hung material",
    Category.MISSED_TACTIC: "missed a tactic",
    Category.OTHER_MISTAKE: "other mistake",
}

DEFAULT_PORT = 8631

SETTINGS = {
    "username": "your Chess.com username (also used to tell your side in pasted PGN)",
    "contact": "contact info added to the User-Agent sent to Chess.com (optional)",
    "stockfish": "path to the Stockfish executable (overrides $STOCKFISH_PATH)",
    "language": "GUI language: zh-TW or en",
    "port": f"local port for `serve` (default {DEFAULT_PORT})",
}


def _parse_color(value: str) -> chess.Color:
    v = value.lower()
    if v in ("w", "white"):
        return chess.WHITE
    if v in ("b", "black"):
        return chess.BLACK
    raise argparse.ArgumentTypeError("color must be 'white' or 'black'")


def _add_engine_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--depth", type=int, default=18, help="engine depth per position")
    p.add_argument(
        "--no-engine", action="store_true", help="only the exact mate-in-1 checks, no Stockfish"
    )
    p.add_argument("--stockfish", help="path to Stockfish (default: $STOCKFISH_PATH)")
    p.add_argument("--threshold", type=float, default=Thresholds.win_drop, help="win%% drop")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="matemortem")
    parser.add_argument("--db", help=f"database file (default: ${db.ENV_VAR} or your data folder)")
    sub = parser.add_subparsers(dest="command", required=True)

    an = sub.add_parser("analyze", help="analyze a PGN file without storing it")
    an.add_argument("pgn", help="PGN file (first game is used); '-' reads stdin")
    who = an.add_mutually_exclusive_group(required=True)
    who.add_argument("--color", type=_parse_color, help="side you played: white or black")
    who.add_argument("--player", help="your name as written in the White/Black tag")
    _add_engine_args(an)
    an.add_argument("--all", action="store_true", help="print every move, not only mistakes")

    cfg = sub.add_parser("config", help="show or change settings")
    cfg_sub = cfg.add_subparsers(dest="action", required=True)
    cfg_set = cfg_sub.add_parser("set", help="change a setting")
    cfg_set.add_argument("key", choices=sorted(SETTINGS))
    cfg_set.add_argument("value")
    cfg_unset = cfg_sub.add_parser("unset", help="remove a setting")
    cfg_unset.add_argument("key", choices=sorted(SETTINGS))
    cfg_sub.add_parser("show", help="print all settings")

    fe = sub.add_parser("fetch", help="download your games from Chess.com")
    fe.add_argument("--user", help="Chess.com username (default: the username setting)")
    span = fe.add_mutually_exclusive_group()
    span.add_argument("--months", type=int, default=3, help="months to fetch the first time")
    span.add_argument("--all", action="store_true", help="fetch your whole history")

    im = sub.add_parser("import", help="store games from a PGN file or a paste")
    im.add_argument("pgn", help="PGN file, may hold several games; '-' reads stdin (paste)")
    im.add_argument("--color", type=_parse_color, help="side you played in every game")
    im.add_argument("--player", help="your name in the PGN (default: the username setting)")

    wo = sub.add_parser("worker", help="analyze games waiting in the queue")
    _add_engine_args(wo)
    wo.add_argument("--retry-failed", action="store_true", help="queue failed games again")
    wo.add_argument("--reanalyze", type=int, nargs="+", metavar="ID", help="queue these games")

    ga = sub.add_parser("games", help="list stored games")
    ga.add_argument("--status", choices=["pending", "running", "done", "failed"])

    sv = sub.add_parser("serve", help="open the GUI in your browser")
    sv.add_argument(
        "--port", type=int, help=f"local port (default: the port setting, else {DEFAULT_PORT})"
    )
    sv.add_argument("--no-browser", action="store_true", help="do not open a browser")
    sv.add_argument("--depth", type=int, default=18, help="engine depth for the analysis queue")
    sv.add_argument("--no-engine", action="store_true", help="queue runs mate-in-1 checks only")

    mc = sub.add_parser("mcp", help="run the MCP server for Claude over stdio")
    mc.add_argument("--no-engine", action="store_true", help="no Stockfish (evaluate is off)")

    sh = sub.add_parser("show", help="show the mistakes of a stored game")
    sh.add_argument("id", type=int)
    sh.add_argument("--all", action="store_true", help="print every move, not only mistakes")
    return parser


# --- helpers ----------------------------------------------------------------


def _read_text(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except FileNotFoundError:
        raise SystemExit(f"error: file not found: {path}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise SystemExit(f"error: could not read {path}: {exc}") from None


def _read_game(path: str) -> chess.pgn.Game:
    game = chess.pgn.read_game(io.StringIO(_read_text(path)))
    if game is None:
        raise SystemExit(f"error: no game found in {path}")
    if game.errors:
        raise SystemExit(f"error: could not parse {path}: {game.errors[0]}")
    return game


def _color_for_player(game: chess.pgn.Game, player: str) -> chess.Color:
    name = player.casefold()
    if game.headers.get("White", "").casefold() == name:
        return chess.WHITE
    if game.headers.get("Black", "").casefold() == name:
        return chess.BLACK
    raise SystemExit(f"error: {player!r} is neither White nor Black in this game")


def _move_label(number: int, color: chess.Color, san: str) -> str:
    return f"{number}. {san}" if color == chess.WHITE else f"{number}... {san}"


def _format_move(
    number: int,
    color: chess.Color,
    san: str,
    before: Evaluation | None,
    after: Evaluation | None,
    category: Category | None,
    mating_moves: Sequence[str],
    best_move: str | None,
) -> str:
    line = _move_label(number, color, san).ljust(14)
    if before is not None and after is not None:
        line += f"{str(before):>11} -> {str(after):<11}"
    if category is not None:
        line += f"  {LABELS[category]}"
        if mating_moves:
            line += f": {', '.join(mating_moves)}"
        elif best_move:
            line += f" (best {best_move})"
    return line.rstrip()


def _open_engine_or_explain(
    args: argparse.Namespace, setting: str | None = None
) -> chess.engine.SimpleEngine | None:
    if args.no_engine:
        return None
    try:
        return open_engine(args.stockfish or setting)
    except StockfishNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        print("hint: use --no-engine for the mate-in-1 checks only", file=sys.stderr)
        raise SystemExit(2) from None


def _connect(args: argparse.Namespace) -> sqlite3.Connection:
    try:
        return db.connect(args.db)
    except (sqlite3.Error, RuntimeError, OSError) as exc:
        raise SystemExit(f"error: cannot open database: {exc}") from None


# --- commands ---------------------------------------------------------------


def cmd_analyze(args: argparse.Namespace) -> int:
    game = _read_game(args.pgn)
    color = args.color if args.player is None else _color_for_player(game, args.player)
    thresholds = Thresholds(win_drop=args.threshold)
    limit = chess.engine.Limit(depth=args.depth)
    engine = _open_engine_or_explain(args)

    side = "White" if color == chess.WHITE else "Black"
    print(f"Analyzing as {side}" + (" (no engine)" if engine is None else f", depth {args.depth}"))
    mistakes = 0
    try:
        for m in iter_analysis(game, color, engine, limit=limit, thresholds=thresholds):
            if m.category is None and not args.all:
                continue
            mistakes += m.category is not None
            print(
                _format_move(
                    m.move_number,
                    m.color,
                    m.san,
                    m.before,
                    m.after,
                    m.category,
                    m.mating_moves,
                    m.best_move,
                )
            )
    finally:
        if engine is not None:
            engine.quit()
    print(f"{mistakes} mistake(s)")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    conn = _connect(args)
    if args.action == "set":
        db.set_setting(conn, args.key, args.value)
    elif args.action == "unset":
        with conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (args.key,))
    else:
        for key, help_text in SETTINGS.items():
            value = db.get_setting(conn, key)
            print(f"{key:<9} {value if value is not None else '(not set)':<24} {help_text}")
        print(f"database  {db.default_path() if args.db is None else args.db}")
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    conn = _connect(args)
    username = args.user or db.get_setting(conn, "username")
    if not username:
        raise SystemExit("error: no username: run `matemortem config set username <name>`")
    contact = db.get_setting(conn, "contact")

    def on_month(url: str, count: int) -> None:
        month = "/".join(url.rstrip("/").split("/")[-2:])
        print(f"  {month}: {count} game(s)" if count else f"  {month}: no new data")

    print(f"Fetching games of {username} from Chess.com")
    try:
        with ChessComClient(contact=contact) as client:
            report = fetch_games(
                conn, client, username, months=args.months, everything=args.all, on_month=on_month
            )
    except ChessComError as exc:
        raise SystemExit(f"error: {exc}") from None
    print(f"{report.added} new, {report.duplicates} already stored")
    for reason, count in sorted(report.skipped.items()):
        print(f"skipped {count}: {reason}")
    if report.added:
        print("run `matemortem worker` to analyze them")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    conn = _connect(args)
    text = _read_text(args.pgn)
    username = args.player or db.get_setting(conn, "username")
    added = duplicates = failed = 0
    for parsed in parse_pgn_text(text, username=username, color=args.color):
        if parsed.game is None:
            failed += 1
            print(f"skipped {parsed.label}: {parsed.error}", file=sys.stderr)
            continue
        game_id = db.insert_game(conn, parsed.game)
        if game_id is None:
            duplicates += 1
        else:
            added += 1
            print(f"#{game_id}  {parsed.game.white} vs {parsed.game.black}")
    if added + duplicates + failed == 0:
        raise SystemExit("error: no games found in the input")
    print(f"{added} new, {duplicates} already stored, {failed} skipped")
    return 1 if failed and not added else 0


def cmd_worker(args: argparse.Namespace) -> int:
    conn = _connect(args)
    if args.retry_failed:
        db.requeue(conn)
    if args.reanalyze:
        missing = [i for i in args.reanalyze if db.get_game(conn, i) is None]
        if missing:
            raise SystemExit(f"error: no game with id {', '.join(map(str, missing))}")
        db.requeue(conn, args.reanalyze)
    lock = WorkerLock(args.db)
    try:
        lock.acquire()
    except WorkerBusyError:
        raise SystemExit(
            "error: another worker is already analyzing this database "
            "(maybe `matemortem serve` is running)"
        ) from None
    engine = _open_engine_or_explain(args, db.get_setting(conn, "stockfish"))
    limit = chess.engine.Limit(depth=args.depth)

    def on_game(row: sqlite3.Row) -> None:
        print(f"#{row['id']}  {row['white']} vs {row['black']} ...", flush=True)

    try:
        report = run_worker(
            conn,
            engine,
            limit=limit,
            thresholds=Thresholds(win_drop=args.threshold),
            on_game=on_game,
        )
    except KeyboardInterrupt:
        db.reset_running(conn)
        print("\nstopped; the unfinished game is back in the queue")
        return 130
    finally:
        if engine is not None:
            engine.quit()
        lock.release()
    for game_id, error in report.failed.items():
        print(f"#{game_id} failed: {error}", file=sys.stderr)
    print(f"{len(report.done)} analyzed, {len(report.failed)} failed")
    return 1 if report.failed else 0


def cmd_games(args: argparse.Namespace) -> int:
    conn = _connect(args)
    rows = db.list_games(conn, args.status)
    if not rows:
        print("no games stored")
        return 0
    for r in rows:
        date = (r["played_at"] or "")[:10] or "?"
        you = {"white": "W", "black": "B"}.get(r["user_color"], "*")
        mistakes = str(r["mistakes"]) if r["status"] == "done" else "-"
        print(
            f"#{r['id']:<5} {date:<10}  {r['status']:<7}  {you}  {mistakes:>3}  "
            f"{r['white']} vs {r['black']}  {r['result'] or ''}".rstrip()
        )
    return 0


def _port_free(port: int) -> bool:
    import socket

    with socket.socket() as probe:
        # Match uvicorn: without this, sockets left in TIME_WAIT by the last
        # run make the port look busy for a minute. (On Windows the flag
        # would allow stealing a live port, and TIME_WAIT does not block.)
        if os.name != "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def cmd_serve(args: argparse.Namespace) -> int:
    import threading
    import webbrowser

    import uvicorn

    from matemortem.web.app import create_app

    port = args.port
    if port is None:
        conn = _connect(args)
        saved = db.get_setting(conn, "port")
        conn.close()
        if saved is not None and not saved.isdigit():
            raise SystemExit(f"error: port setting {saved!r} is not a number")
        port = int(saved) if saved else DEFAULT_PORT
    args.port = port

    if not _port_free(port):
        raise SystemExit(
            f"error: port {port} is in use; is Matemortem already running? "
            "Try --port with another number."
        )
    app = create_app(args.db, use_engine=not args.no_engine, depth=args.depth)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Matemortem is running at {url} (Ctrl-C to quit)")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    conn = _connect(args)
    game = db.get_game(conn, args.id)
    if game is None:
        raise SystemExit(f"error: no game with id {args.id}")
    print(f"#{game['id']}  {game['white']} vs {game['black']}  {game['result'] or ''}".rstrip())
    if game["status"] != "done":
        print(f"status: {game['status']}" + (f" ({game['error']})" if game["error"] else ""))
    if game["engine"]:
        print(f"{game['engine']}, depth {game['depth']}")
    mistakes = 0
    for r in db.get_moves(conn, args.id):
        category = Category(r["category"]) if r["category"] else None
        if game["user_color"] != "both" and r["color"] != game["user_color"]:
            category = None
        if category is None and not args.all:
            continue
        mistakes += category is not None
        print(
            _format_move(
                r["move_number"],
                db.parse_color(r["color"]),
                r["san"],
                Evaluation.from_text(r["eval_before"]) if r["eval_before"] else None,
                Evaluation.from_text(r["eval_after"]) if r["eval_after"] else None,
                category,
                r["mating_moves"].split(),
                (r["best_pv"].split() or [None])[0],
            )
        )
    print(f"{mistakes} mistake(s)")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    # stdout carries the protocol: nothing else may be printed there.
    from matemortem.mcp_server import run

    _connect(args).close()  # fail early, on stderr, if the database is unusable
    run(args.db, use_engine=not args.no_engine)
    return 0


COMMANDS = {
    "analyze": cmd_analyze,
    "config": cmd_config,
    "fetch": cmd_fetch,
    "import": cmd_import,
    "worker": cmd_worker,
    "games": cmd_games,
    "show": cmd_show,
    "serve": cmd_serve,
    "mcp": cmd_mcp,
}


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except BrokenPipeError:
        # Output piped into `head` or similar that closed early.
        sys.stderr.close()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
