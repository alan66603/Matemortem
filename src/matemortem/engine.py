"""Stockfish access and evaluation helpers.

All stored evaluations are from White's point of view. Convert to a side's
point of view only at the moment of comparison, via `Evaluation.pov`.
"""

from __future__ import annotations

import math
import os
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import chess
import chess.engine

ENV_VAR = "STOCKFISH_PATH"
T = TypeVar("T")

# Lichess's logistic fit from centipawns to expected score.
_WIN_K = 0.00368208


class StockfishNotFoundError(RuntimeError):
    pass


def find_stockfish(path: str | os.PathLike[str] | None = None) -> Path:
    """Locate the Stockfish binary.

    Order: explicit `path`, then the STOCKFISH_PATH environment variable,
    then `stockfish` on PATH.
    """
    candidates: list[tuple[str, str]] = []
    if path is not None:
        candidates.append(("argument", str(path)))
    env = os.environ.get(ENV_VAR)
    if env:
        candidates.append((ENV_VAR, env))

    for source, raw in candidates:
        p = Path(raw).expanduser()
        if p.is_file():
            return p
        raise StockfishNotFoundError(
            f"Stockfish not found at {p} (from {source}). "
            f"Point {ENV_VAR} at the Stockfish executable itself, not its folder."
        )

    on_path = shutil.which("stockfish")
    if on_path:
        return Path(on_path)

    raise StockfishNotFoundError(
        "Stockfish not found. Download it from https://stockfishchess.org/download/ "
        f"and set {ENV_VAR} to the executable, for example:\n"
        f'  Windows (PowerShell): $env:{ENV_VAR} = "C:\\tools\\stockfish\\stockfish.exe"\n'
        f"  Linux/macOS:          export {ENV_VAR}=/usr/local/bin/stockfish"
    )


def open_engine(
    path: str | os.PathLike[str] | None = None, *, threads: int = 1, hash_mb: int = 64
) -> chess.engine.SimpleEngine:
    """Start Stockfish. Use as a context manager so the process is closed."""
    engine = chess.engine.SimpleEngine.popen_uci(str(find_stockfish(path)))
    engine.configure({"Threads": threads, "Hash": hash_mb})
    return engine


def win_percent_from_cp(cp: float) -> float:
    """Expected score in percent (0-100) for the side `cp` is measured for."""
    return 100.0 / (1.0 + math.exp(-_WIN_K * cp))


@dataclass(frozen=True)
class Evaluation:
    """A position evaluation, always stored from White's point of view."""

    score: chess.engine.Score  # White's POV

    @classmethod
    def from_pov(cls, pov_score: chess.engine.PovScore) -> Evaluation:
        return cls(pov_score.white())

    @classmethod
    def for_terminal(cls, board: chess.Board) -> Evaluation | None:
        """Evaluation for a finished game, or None if the game is not over."""
        if board.is_checkmate():
            # The side to move has been mated.
            mated = chess.engine.PovScore(-chess.engine.MateGiven, board.turn)
            return cls.from_pov(mated)
        if board.is_game_over(claim_draw=False):
            return cls(chess.engine.Cp(0))
        return None

    def to_text(self) -> str:
        """Compact form for storage: "cp 35", "mate 3", "mate -2".

        A finished checkmate is "mate +0" (White has mated) or "mate -0"
        (White is mated).
        """
        m = self.score.mate()
        if m is None:
            return f"cp {self.score.score()}"
        if m == 0:
            return "mate +0" if self.score == chess.engine.MateGiven else "mate -0"
        return f"mate {m}"

    @classmethod
    def from_text(cls, text: str) -> Evaluation:
        kind, _, value = text.partition(" ")
        if kind == "cp":
            return cls(chess.engine.Cp(int(value)))
        if kind == "mate":
            if value == "+0":
                return cls(chess.engine.MateGiven)
            if value == "-0":
                return cls(-chess.engine.MateGiven)
            return cls(chess.engine.Mate(int(value)))
        raise ValueError(f"bad evaluation text: {text!r}")

    def pov(self, color: chess.Color) -> chess.engine.Score:
        return self.score if color == chess.WHITE else -self.score

    def cp(self, color: chess.Color = chess.WHITE) -> int | None:
        return self.pov(color).score()

    def mate(self, color: chess.Color = chess.WHITE) -> int | None:
        """Moves to mate from `color`'s view: positive = `color` mates.

        A finished checkmate is 0; check `win_percent` for who won.
        """
        return self.pov(color).mate()

    def win_percent(self, color: chess.Color) -> float:
        s = self.pov(color)
        if s.is_mate():
            return 100.0 if s > chess.engine.Cp(0) else 0.0
        return win_percent_from_cp(s.score())

    def __str__(self) -> str:
        m = self.mate()
        if m is not None:
            if self.score == chess.engine.MateGiven:
                return "1-0 (mate)"
            if m == 0:
                return "0-1 (mate)"
            return f"#{m}" if m > 0 else f"#-{-m}"
        return f"{self.cp() / 100:+.2f}"


class EngineService:
    """One Stockfish process shared by interactive requests, one call at a time.

    `path_getter` is asked for the configured path each time the engine is
    (re)started, so a new path from the settings page takes effect without a
    server restart.
    """

    def __init__(self, path_getter: Callable[[], str | None] = lambda: None) -> None:
        self._path_getter = path_getter
        self._lock = threading.Lock()
        self._engine: chess.engine.SimpleEngine | None = None
        self._path: str | None = None
        self.name: str | None = None

    def run(self, fn: Callable[[chess.engine.SimpleEngine], T]) -> T:
        """Call fn(engine) under the lock. Raises StockfishNotFoundError."""
        with self._lock:
            engine = self._ensure()
            try:
                return fn(engine)
            except chess.engine.EngineTerminatedError:
                # Crashed or killed: start a fresh process and try once more.
                self._engine = None
                return fn(self._ensure())

    def _ensure(self) -> chess.engine.SimpleEngine:
        path = self._path_getter()
        if self._engine is not None and path == self._path:
            return self._engine
        self._close()
        self._engine = open_engine(path)
        self._path = path
        self.name = self._engine.id.get("name")
        return self._engine

    def _close(self) -> None:
        if self._engine is not None:
            try:
                self._engine.quit()
            except chess.engine.EngineError:
                pass
            self._engine = None

    def close(self) -> None:
        with self._lock:
            self._close()
