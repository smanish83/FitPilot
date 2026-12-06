"""Shared connector types."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ImportResult:
    source: str
    workouts: int = 0
    strength_sets: int = 0
    daily_metrics: int = 0
    benchmarks: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class ConnectorError(RuntimeError):
    """Raised with a message that is safe and useful to show to the user."""


# How each activity label from a source maps onto FitPilot's small set of types.
ACTIVITY_TYPES = (
    "run", "walk", "hike", "cycle", "swim", "row", "strength", "hiit",
    "crossfit", "orangetheory", "yoga", "other",
)

_KEYWORDS = (
    ("run", ("run", "jog", "treadmill")),
    ("walk", ("walk",)),
    ("hike", ("hik",)),
    ("cycle", ("cycl", "bik", "ride", "spin")),
    ("swim", ("swim",)),
    ("row", ("row",)),
    ("crossfit", ("crossfit", "cross training", "crosstraining", "functional")),
    ("strength", ("strength", "weight", "lifting", "resistance")),
    ("hiit", ("hiit", "interval", "bootcamp", "circuit")),
    ("yoga", ("yoga", "pilates", "mind")),
)


def classify_activity(label: str | None) -> str:
    low = (label or "").lower()
    for activity, words in _KEYWORDS:
        if any(w in low for w in words):
            return activity
    return "other"
