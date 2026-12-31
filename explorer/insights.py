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

UNKNOWN_SENDER = Party("Your apps", "AWS doesn’t say which")
UNKNOWN_READER = Party("Your apps", "AWS doesn’t say which")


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


@dataclass
class Lane:
    """One row of the flow map: who sends, the queue, who processes, what failed."""

    queue: Queue
    status: str
    senders: list[Party]
    readers: list[Party]
    arriving: float | None = None
    finished: float | None = None
    oldest: float | None = None
    failed: int = 0

    @property
    def name(self) -> str:
        return self.queue.name

    @property
    def problem(self) -> bool:
        return self.status in PROBLEMS

    @property
    def sender(self) -> Party:
        return self.senders[0] if self.senders else UNKNOWN_SENDER

    @property
    def reader(self) -> Party:
        return self.readers[0] if self.readers else UNKNOWN_READER

    @property
    def more_senders(self) -> int:
        return max(0, len(self.senders) - 1)

    @property
    def more_readers(self) -> int:
        return max(0, len(self.readers) - 1)

    @property
    def arriving_text(self) -> str:
        return rate_text(self.arriving)

    @property
    def finished_text(self) -> str:
        return rate_text(self.finished)

    @property
    def arriving_dots(self) -> range:
        return dots(self.arriving)

    @property
    def finished_dots(self) -> range:
        return dots(self.finished)

    @property
    def note(self) -> str:
        if not self.queue.waiting:
            return "Nothing waiting"
        age = f", oldest {short_duration(self.oldest)}" if self.oldest else ""
        return f"{self.queue.waiting:,} waiting{age}"


def dots(rate: float | None) -> range:
    """How many dots travel along a line: more for a busier one, five at most."""
    return range(min(5, -(-round(rate) // 20) or 1) if rate and rate > 0 else 0)


def recent_rate(values: list[float], minutes: int = 1) -> float:
    window = values[-(RATE_WINDOW + METRIC_LAG) : -METRIC_LAG] or values
    return sum(window) / (len(window) * minutes) if window else 0.0


def latest(values: list[float | None]) -> float | None:
    return next((value for value in reversed(values[-10:]) if value is not None), None)


def judge(queue: Queue, arriving: float | None, finished: float | None, oldest: float | None, failed: int) -> str:
    if arriving is None or finished is None:
        return FAILING if failed else UNKNOWN
    if queue.waiting and not finished and (oldest or 0) > 300:
        return STUCK
    if queue.waiting >= 10 and arriving >= 1 and finished < arriving * 0.8:
        return BEHIND
    if failed:
        return FAILING
    if not (arriving or finished or queue.waiting or queue.busy):
        return QUIET
    return HEALTHY


ORDER = {STUCK: 0, BEHIND: 1, FAILING: 2, HEALTHY: 3, UNKNOWN: 4, QUIET: 5}


def failed_counts(queues: list[Queue]) -> dict[str, int]:
    """Messages set aside for each queue, by queue name."""
    waiting = {queue.arn: queue.waiting for queue in queues}
    return {queue.name: waiting.get(queue.dlq_arn, 0) for queue in queues if queue.dlq_arn}


def dead_letter_names(queues: list[Queue]) -> set[str]:
    """Queues that exist to hold another queue's failures. Judged by who points at them,
    not by whether the name happens to contain 'dlq'."""
    targets = {queue.dlq_arn for queue in queues if queue.dlq_arn}
    return {queue.name for queue in queues if queue.arn in targets}


def build_lanes(queues: list[Queue], series: dict[str, Series], links: dict[str, Links]) -> list[Lane]:
    failed, aside = failed_counts(queues), dead_letter_names(queues)
    lanes = []
    for queue in queues:
        if queue.name in aside:
            continue
        found, link = series.get(queue.name), links.get(queue.name, Links())
        arriving = recent_rate(found.sent, found.minutes) if found else None
        finished = recent_rate(found.deleted, found.minutes) if found else None
        oldest = latest(found.oldest) if found else None
        count = failed.get(queue.name, 0)
        status = judge(queue, arriving, finished, oldest, count)
        lanes.append(Lane(queue, status, link.senders, link.readers, arriving, finished, oldest, count))
    return sorted(lanes, key=lambda lane: (ORDER[lane.status], -(lane.arriving or 0), -lane.queue.waiting, lane.name))


def headline(lanes: list[Lane]) -> tuple[str, str]:
    """The one thing to know, and one sentence of support."""
    if not lanes:
        return "No queues here yet", "Create your first queue, or switch to another region."
    stuck = [lane for lane in lanes if lane.status == STUCK]
    behind = [lane for lane in lanes if lane.status == BEHIND]
    failing = [lane for lane in lanes if lane.failed]
    rest = " Your other queues are keeping up." if len(lanes) > len(stuck) + len(behind) else ""
    if len(stuck) + len(behind) > 1:
        names = [lane.name for lane in stuck + behind]
        shown = join(names) if len(names) <= 3 else f"{join(names[:2])}, and {len(names) - 2} more"
        return f"{len(names)} queues need attention", f"Work is piling up in {shown}.{rest}"
    if stuck:
        lane = stuck[0]
        waiting = plural(lane.queue.waiting, "message")
        return f"{lane.name} has stopped", f"{waiting} waiting and nothing is processing them.{rest}"
    if behind:
        lane = behind[0]
        done = "none" if not lane.finished else f"only {max(1, round(lane.finished)):,}"
        verb = "gets" if done == "only 1" else "get"
        arrives = f"{plural(round(lane.arriving or 0), 'message')} arrive every minute"
        return f"{lane.name} is falling behind", f"{arrives} and {done} {verb} finished.{rest}"
    if failing:
        total = sum(lane.failed for lane in failing)
        names = [lane.name for lane in failing]
        shown = join(names) if len(names) <= 3 else plural(len(names), "queue")
        moving = "Everything else is moving." if len(lanes) > len(failing) else "New messages are still moving."
        return f"{plural(total, 'failed message')} to look at", f"In {shown}. {moving}"
    if all(lane.status == UNKNOWN for lane in lanes):
        total = sum(lane.queue.waiting for lane in lanes)
        return f"{plural(total, 'message')} waiting", "We can’t see how fast they move yet. The note below says why."
    if all(lane.status == QUIET for lane in lanes):
        return "All quiet", "No messages have moved in the last few minutes."
    return "Everything is moving", "Every queue is keeping up with what arrives."


# Activity ------------------------------------------------------------------------------


MEASURED, HISTORY, YOU, RECORDED = "Measured by AWS", "Account history", "You", "Message log"


# Chart ---------------------------------------------------------------------------------
