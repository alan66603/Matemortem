"""Shared data types."""

from __future__ import annotations

from enum import Enum


class Category(str, Enum):
    """Mistake categories, in the priority order they are checked."""

    MISSED_MATE_IN_1 = "missed_mate_in_1"
    ALLOWED_MATE_IN_1 = "allowed_mate_in_1"
    ALLOWED_SHORT_MATE = "allowed_short_mate"
    MISSED_SHORT_MATE = "missed_short_mate"
    HUNG_MATERIAL = "hung_material"
    MISSED_TACTIC = "missed_tactic"
    OTHER_MISTAKE = "other_mistake"

    @property
    def priority(self) -> int:
        return list(Category).index(self) + 1


class Grade(str, Enum):
    """How good a single move was, judged by the mover's win-percentage drop."""

    BEST = "best"
    GOOD = "good"
    INACCURACY = "inaccuracy"
    MISTAKE = "mistake"
    BLUNDER = "blunder"
