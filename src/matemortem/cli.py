"""Command-line entry point: `matemortem analyze game.pgn --color white`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

import chess
import chess.engine
import chess.pgn

from matemortem.analysis import Thresholds, iter_analysis
from matemortem.engine import StockfishNotFoundError, open_engine
from matemortem.models import Category

LABELS = {
    Category.MISSED_MATE_IN_1: "missed mate in 1",
    Category.ALLOWED_MATE_IN_1: "allowed mate in 1",
    Category.ALLOWED_SHORT_MATE: "allowed a short mate",
    Category.MISSED_SHORT_MATE: "missed a short mate",
    Category.HUNG_MATERIAL: "hung material",
    Category.MISSED_TACTIC: "missed a tactic",
    Category.OTHER_MISTAKE: "other mistake",
}


def _parse_color(value: str) -> chess.Color:
    v = value.lower()
    if v in ("w", "white"):
        return chess.WHITE
    if v in ("b", "black"):
        return chess.BLACK
    raise argparse.ArgumentTypeError("color must be 'white' or 'black'")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="matemortem")
    sub = parser.add_subparsers(dest="command", required=True)

    an = sub.add_parser("analyze", help="find and classify mistakes in a PGN game")
    an.add_argument("pgn", help="PGN file (first game is used); '-' reads stdin")
    who = an.add_mutually_exclusive_group(required=True)
    who.add_argument("--color", type=_parse_color, help="side you played: white or black")
    who.add_argument("--player", help="your name as written in the White/Black tag")
    an.add_argument("--depth", type=int, default=18, help="engine depth per position")
    an.add_argument(
        "--no-engine", action="store_true", help="only the exact mate-in-1 checks, no Stockfish"
    )
    an.add_argument("--stockfish", help="path to Stockfish (default: $STOCKFISH_PATH)")
    an.add_argument("--threshold", type=float, default=Thresholds.win_drop, help="win%% drop")
    an.add_argument("--all", action="store_true", help="print every move, not only mistakes")
    return parser


def _read_game(path: str) -> chess.pgn.Game:
    if path == "-":
        game = chess.pgn.read_game(sys.stdin)
    else:
        try:
            with open(path, encoding="utf-8-sig") as f:
                game = chess.pgn.read_game(f)
        except FileNotFoundError:
            raise SystemExit(f"error: file not found: {path}") from None
        except (OSError, UnicodeDecodeError) as exc:
            raise SystemExit(f"error: could not read {path}: {exc}") from None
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


def _analyze(args: argparse.Namespace) -> int:
    game = _read_game(args.pgn)
    color = args.color if args.player is None else _color_for_player(game, args.player)
    thresholds = Thresholds(win_drop=args.threshold)
    limit = chess.engine.Limit(depth=args.depth)

    engine = None
    if not args.no_engine:
        try:
            engine = open_engine(args.stockfish)
        except StockfishNotFoundError as exc:
            print(f"error: {exc}", file=sys.stderr)
            print("hint: use --no-engine for the mate-in-1 checks only", file=sys.stderr)
            return 2

    side = "White" if color == chess.WHITE else "Black"
    print(f"Analyzing as {side}" + (" (no engine)" if engine is None else f", depth {args.depth}"))
    mistakes = 0
    try:
        for m in iter_analysis(game, color, engine, limit=limit, thresholds=thresholds):
            if m.category is None and not args.all:
                continue
            line = _move_label(m.move_number, m.color, m.san).ljust(14)
            if m.before is not None and m.after is not None:
                line += f"{str(m.before):>11} -> {str(m.after):<11}"
            if m.category is not None:
                mistakes += 1
                line += f"  {LABELS[m.category]}"
                if m.mating_moves:
                    line += f": {', '.join(m.mating_moves)}"
                elif m.best_move:
                    line += f" (best {m.best_move})"
            print(line.rstrip())
    finally:
        if engine is not None:
            engine.quit()
    print(f"{mistakes} mistake(s)")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "analyze":
        return _analyze(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
