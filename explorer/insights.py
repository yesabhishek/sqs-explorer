"""Turns numbers into sentences: what is healthy, what is stuck, why, and what to try.

Pure functions over the types in aws/types.py, so all of this can be tested without AWS.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .aws.types import Change, Links, Party, Queue, Series, Transfer

BEHIND, STUCK, FAILING, HEALTHY, QUIET, UNKNOWN = "behind", "stuck", "failing", "healthy", "quiet", "unknown"
PROBLEMS = (STUCK, BEHIND)
RATE_WINDOW = 5  # minutes a rate is averaged over
METRIC_LAG = 2  # CloudWatch's newest minutes are usually still filling up


def plural(count: int, word: str) -> str:
    return f"{count:,} {word if count == 1 else word + 's'}"


def duration(seconds: float) -> str:
    """'2 minutes', '4 days'. Rounds to the unit a person would use."""
    seconds = int(seconds)
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            value = seconds / size
            text = f"{value:.1f}".removesuffix(".0") if value < 10 else str(round(value))
            return f"{text} {word}{'' if text == '1' else 's'}"
    return plural(seconds, "second")


def short_duration(seconds: float) -> str:
    """'42 sec', '21 min': for places with little room."""
    for size, word in ((86400, "days"), (3600, "hr"), (60, "min")):
        if seconds >= size:
            value = round(seconds / size)
            return f"{value} {'day' if value == 1 and word == 'days' else word}"
    return f"{int(seconds)} sec"


def rate_text(rate: float | None) -> str:
    if rate is None:
        return "Unknown"
    if rate <= 0:
        return "None"
    if rate < 1:
        return "Under 1 a minute"
    return f"{round(rate):,} a minute"


def join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# Activity ------------------------------------------------------------------------------


MEASURED, HISTORY, YOU, RECORDED = "Measured by AWS", "Account history", "You", "Message log"


# Chart ---------------------------------------------------------------------------------
