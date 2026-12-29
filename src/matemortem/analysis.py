"""Per-move game analysis and mistake classification.

Every position of the mainline is evaluated once. A move's "before" is the
position it was played from; its "after" is the next position, whose
principal variation is the opponent's best reply line.

Categories 1 and 2 come from `matemortem.mate` (exact, no engine). The rest
compare win percentages from the user's point of view.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

import chess
import chess.engine
import chess.pgn

from matemortem.engine import Evaluation
from matemortem.mate import check_move
from matemortem.material import material_swing
from matemortem.models import Category, Grade

DEFAULT_LIMIT = chess.engine.Limit(depth=18)


@dataclass(frozen=True)
class Thresholds:
    # Drop in the user's win percentage (0-100 scale) that counts as a mistake.
    win_drop: float = 20.0
    # Net material (pawn units) that counts as "wins material".
    material: int = 2
    # Longest forced mate, in moves, that counts as a "short" mate.
    short_mate: int = 3


DEFAULT_THRESHOLDS = Thresholds()

# Minimum win-percentage drop for each grade below "good", worst first. The
# mistake step matches Thresholds.win_drop, so a "mistake" or "blunder" is
# what would become a drill in an analyzed game.
GRADE_STEPS: tuple[tuple[float, Grade], ...] = (
    (30.0, Grade.BLUNDER),
    (20.0, Grade.MISTAKE),
    (10.0, Grade.INACCURACY),
)


def grade_move(
    before: Evaluation, after: Evaluation, color: chess.Color, *, is_best: bool
) -> tuple[Grade, float]:
    """Grade a move from the evaluations around it; returns (grade, drop).

    `is_best` says whether it was the engine's first choice. The drop is in
    the mover's win percentage, never below zero.
    """
    drop = max(0.0, before.win_percent(color) - after.win_percent(color))
    if is_best:
        return Grade.BEST, drop
    for step, grade in GRADE_STEPS:
        if drop >= step:
            return grade, drop
    return Grade.GOOD, drop


@dataclass(frozen=True)
class PositionInfo:
    evaluation: Evaluation | None
    pv: tuple[chess.Move, ...] = ()


@dataclass
class MoveAnalysis:
    ply: int
    move_number: int
    color: chess.Color
    move: chess.Move
    san: str
    fen_before: str
    before: Evaluation | None
    after: Evaluation | None
    best_pv: tuple[str, ...] = ()  # mover's best line from the position before, SAN
    reply_pv: tuple[str, ...] = ()  # opponent's best line after the move, SAN
    category: Category | None = None
    mating_moves: tuple[str, ...] = ()  # for categories 1 and 2
    material_lost: int | None = None  # along move + reply_pv, mover's view
    material_missed: int | None = None  # along best_pv, mover's view

    @property
    def best_move(self) -> str | None:
        return self.best_pv[0] if self.best_pv else None

    def win_drop(self) -> float | None:
        """How much the mover's win percentage fell with this move."""
        if self.before is None or self.after is None:
            return None
        return self.before.win_percent(self.color) - self.after.win_percent(self.color)


@dataclass
class GameAnalysis:
    color: chess.Color
    moves: list[MoveAnalysis] = field(default_factory=list)

    @property
    def mistakes(self) -> list[MoveAnalysis]:
        return [m for m in self.moves if m.color == self.color and m.category is not None]


def _san_line(board: chess.Board, moves: tuple[chess.Move, ...]) -> tuple[str, ...]:
    b = board.copy(stack=False)
    out = []
    for move in moves:
        if move not in b.legal_moves:
            break
        out.append(b.san(move))
        b.push(move)
    return tuple(out)


def _evaluate(
    board: chess.Board,
    engine: chess.engine.SimpleEngine | None,
    limit: chess.engine.Limit,
) -> PositionInfo:
    terminal = Evaluation.for_terminal(board)
    if terminal is not None:
        return PositionInfo(terminal)
    if engine is None:
        return PositionInfo(None)
    info = engine.analyse(board, limit)
    return PositionInfo(Evaluation.from_pov(info["score"]), tuple(info.get("pv", ())))


def _mover_mate(ev: Evaluation, color: chess.Color) -> int | None:
    """Moves for `color` to deliver mate, or None if `color` is not mating."""
    m = ev.mate(color)
    if m is None or ev.win_percent(color) < 100.0:
        return None
    return m


def _opponent_mate(ev: Evaluation, color: chess.Color) -> int | None:
    """Moves for `color`'s opponent to deliver mate, or None."""
    return _mover_mate(ev, not color)


def classify(
    ma: MoveAnalysis,
    board_before: chess.Board,
    before: PositionInfo,
    after: PositionInfo,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> Category | None:
    """Assign categories 3-7 to a move. Categories 1-2 are handled earlier."""
    if before.evaluation is None or after.evaluation is None:
        return None
    color = ma.color
    ev_b, ev_a = before.evaluation, after.evaluation
    drop = ma.win_drop() or 0.0
    significant = drop >= thresholds.win_drop

    # Material along each line, from the mover's view.
    lost = -material_swing(board_before, (ma.move, *after.pv), color)
    missed = material_swing(board_before, before.pv, color)
    ma.material_lost = lost
    ma.material_missed = missed

    # 3. Allowed a short forced mate that was not there before.
    opp_after = _opponent_mate(ev_a, color)
    opp_before = _opponent_mate(ev_b, color)
    if (
        opp_after is not None
        and 2 <= opp_after <= thresholds.short_mate
        and not (opp_before is not None and opp_before <= thresholds.short_mate)
    ):
        return Category.ALLOWED_SHORT_MATE

    # 4. Had a short mate and the move made things clearly worse.
    own_before = _mover_mate(ev_b, color)
    if own_before is not None and 2 <= own_before <= thresholds.short_mate and significant:
        return Category.MISSED_SHORT_MATE

    # A forced mate that is merely slowed down keeps the win percentage at
    # 100, so throwing away material there would otherwise go unnoticed.
    own_after = _mover_mate(ev_a, color)
    mate_slowed = own_before is not None and (own_after is None or own_after >= own_before)
    if mate_slowed:
        # Only the move and the immediate reply: later moves in a mating
        # line (promotions, mopping up) would hide the loss.
        lost_now = -material_swing(board_before, (ma.move, *after.pv), color, min_plies=2)
        if lost_now >= thresholds.material:
            ma.material_lost = lost_now
            return Category.HUNG_MATERIAL

    if not significant:
        return None
    if lost >= thresholds.material:
        return Category.HUNG_MATERIAL
    if missed >= thresholds.material:
        return Category.MISSED_TACTIC
    return Category.OTHER_MISTAKE


def iter_analysis(
    game: chess.pgn.Game,
    color: chess.Color | None,
    engine: chess.engine.SimpleEngine | None,
    *,
    limit: chess.engine.Limit = DEFAULT_LIMIT,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> Iterator[MoveAnalysis]:
    """Analyze the mainline move by move, yielding each result as it is ready.

    Every move gets evaluations; only `color`'s moves are classified
    (both sides' with `color=None`, for games you played against yourself).
    With `engine=None`, only the engine-free categories (1 and 2) are found.
    """
    board = game.board()
    moves = list(game.mainline_moves())
    if not moves:
        return
    current = _evaluate(board, engine, limit)
    for ply, move in enumerate(moves):
        board_before = board.copy(stack=False)
        board.push(move)
        nxt = _evaluate(board, engine, limit)

        ma = MoveAnalysis(
            ply=ply,
            move_number=board_before.fullmove_number,
            color=board_before.turn,
            move=move,
            san=board_before.san(move),
            fen_before=board_before.fen(),
            before=current.evaluation,
            after=nxt.evaluation,
            best_pv=_san_line(board_before, current.pv),
            reply_pv=_san_line(board, nxt.pv),
        )
        if color is None or ma.color == color:
            exact = check_move(board_before, move)
            if exact is not None:
                ma.category, mates = exact
                ma.mating_moves = tuple(mates)
            else:
                ma.category = classify(ma, board_before, current, nxt, thresholds)
        yield ma
        current = nxt


def analyze_game(
    game: chess.pgn.Game,
    color: chess.Color,
    engine: chess.engine.SimpleEngine | None,
    *,
    limit: chess.engine.Limit = DEFAULT_LIMIT,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> GameAnalysis:
    result = GameAnalysis(color)
    result.moves.extend(iter_analysis(game, color, engine, limit=limit, thresholds=thresholds))
    return result
