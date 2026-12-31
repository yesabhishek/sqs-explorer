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
CAUSE_WINDOW = timedelta(minutes=15)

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


@dataclass
class Explanation:
    see: str
    do: str
    cause: Change | None = None


def slowdown_start(series: Series) -> datetime | None:
    """When finishing dropped below arriving and stayed there. None if it was always so."""
    start = None
    usable = len(series.times) - (METRIC_LAG if series.minutes == 1 else 0)
    for i in range(usable - 1, -1, -1):
        if series.sent[i] and series.deleted[i] >= series.sent[i] * 0.8:
            return start
        if series.sent[i]:
            start = series.times[i]
    return None


def before(series: Series, moment: datetime) -> float:
    """The usual finishing rate, per minute, up to `moment`."""
    values = [done for time, done in zip(series.times, series.deleted, strict=True) if time < moment]
    return sum(values) / (len(values) * series.minutes) if values else 0.0


def find_cause(lane: Lane, changes: list[Change], start: datetime) -> Change | None:
    """The change to this queue or its readers closest before the trouble began."""
    readers = {party.name for party in lane.readers}
    for change in sorted(changes, key=lambda change: change.at, reverse=True):
        related = change.target in readers or lane.name in change.queues
        # Metrics are stamped at the start of their minute, so allow one after.
        if related and start - CAUSE_WINDOW <= change.at <= start + timedelta(minutes=1):
            return change
    return None


def explain(lane: Lane, series: Series | None, changes: list[Change], now: datetime) -> Explanation:
    reader = lane.reader.name if lane.readers else "Whatever reads this queue"
    limit = lane.queue.max_receives
    failed = f" {plural(lane.failed, 'message')} failed {limit} times." if lane.failed and limit else ""
    retry = "Open the queue to read the failed messages and try them again."

    if series is None:
        see = f"{plural(lane.queue.waiting, 'message')} waiting and {lane.queue.busy:,} in progress.{failed}"
        return Explanation(
            see, retry if lane.failed else "Its speed shows up here once AWS has measured it for a minute or two."
        )

    if lane.problem:
        start = slowdown_start(series)
        cause = find_cause(lane, changes, start) if start else None
        if lane.status == STUCK:
            see = f"{reader} hasn’t finished a message in the last few minutes."
        elif start:
            ago = duration((now - start).total_seconds())
            was, now_rate = round(before(series, start)), round(lane.finished or 0)
            grows = round((lane.arriving or 0) - (lane.finished or 0))
            see = f"{reader} finished {was:,} a minute until {ago} ago. "
            see += f"Now it finishes {now_rate:,}, so the line grows by {grows:,} every minute."
        else:
            see = f"{reader} has finished less than what arrives for the whole hour."
        see += failed
        if cause:
            who = cause.who
            do = f"It started right after {who} changed {cause.target}. Ask {who} about it, or undo the change."
        elif any("turned off" in party.kind for party in lane.readers):
            do = f"{reader} is turned off for this queue. Turn it back on in the Lambda console."
        elif lane.readers:
            do = f"Check the logs of {reader} for errors. If there are none, let it run more copies at once."
        else:
            do = "Check that the app reading this queue is running, and look in its logs for errors."
        return Explanation(see, do, cause)

    if lane.status == QUIET:
        moved = sum(series.sent) + sum(series.deleted)
        return Explanation(
            "Nothing in the last few minutes." if moved else "No messages in the last hour.",
            "Nothing to do. Send a test message if you want to see it work.",
        )
    see = f"{reader} keeps up with everything that arrives.{failed}"
    return Explanation(see, retry if lane.failed else "Nothing to do. This queue is healthy.")


# Activity ------------------------------------------------------------------------------


@dataclass
class Event:
    """One line of the activity log."""

    at: datetime
    what: str
    more: str
    source: str
    detail: str
    raw: str
    problem: bool = False
    queue: str = ""

    @property
    def is_change(self) -> bool:
        return self.source in (HISTORY, YOU)

    @property
    def key(self) -> str:
        """The same for the same event every time, so the page can keep its place."""
        return hashlib.md5(f"{self.at.isoformat()}{self.what}".encode(), usedforsecurity=False).hexdigest()[:12]


MEASURED, HISTORY, YOU, RECORDED = "Measured by AWS", "Account history", "You", "Message log"

# CloudTrail's names for things, as sentences.
CHANGE_WORDS = {
    "CreateQueue": "created the queue {}",
    "DeleteQueue": "deleted the queue {}",
    "SetQueueAttributes": "changed the settings of {}",
    "PurgeQueue": "emptied {}",
    "StartMessageMoveTask": "retried the failed messages in {}",
    "UpdateFunctionCode": "deployed new code to {}",
    "UpdateFunctionConfiguration": "changed the settings of {}",
    "PutFunctionConcurrency": "changed how many copies of {} can run",
    "DeleteFunctionConcurrency": "removed the limit on copies of {}",
    "CreateEventSourceMapping": "connected {} to a queue",
    "UpdateEventSourceMapping": "changed how {} reads its queue",
    "DeleteEventSourceMapping": "disconnected {} from a queue",
}


def change_events(changes: list[Change], readers: dict[str, list[str]]) -> list[Event]:
    """`readers` maps a function name to the queues it reads. Other functions are left out."""
    events = []
    for change in changes:
        queues = list(change.queues) or readers.get(change.target, [])
        if not queues:
            continue
        what = f"{change.who} {CHANGE_WORDS.get(change.event, 'changed {}').format(change.target)}"
        related = f"Affects {join(queues)}" if change.target not in queues else ""
        detail = change.detail[:1].upper() + change.detail[1:]
        events.append(
            Event(
                at=change.at,
                what=what,
                more=detail or related or "Changed in AWS",
                source=HISTORY,
                detail=related + "." if related else "Recorded by CloudTrail in your AWS account.",
                raw=f"CloudTrail: {change.event}",
                queue=" ".join(queues),
            )
        )
    return events


def transfer_events(transfers: list[Transfer]) -> list[Event]:
    words = {"SendMessage": "sent to", "ReceiveMessage": "read from", "DeleteMessage": "finished a message in"}
    return [
        Event(
            at=item.at,
            what=f"{item.who} {words.get(item.event, 'used')} {item.queue}",
            more=f"Message {item.message_id}" if item.message_id else "One request",
            source=RECORDED,
            detail="Recorded by CloudTrail data events, which are turned on in your account.",
            raw=f"CloudTrail: {item.event}",
            queue=item.queue,
        )
        for item in transfers
    ]


def metric_events(queues: list[Queue], series: dict[str, Series]) -> list[Event]:
    """Find the moments worth logging in a day of measurements."""
    aside = dead_letter_names(queues)
    sources: dict[str, list[Queue]] = {}
    for queue in queues:
        if queue.dlq_name:
            sources.setdefault(queue.dlq_name, []).append(queue)
    events: list[Event] = []
    for name, found in series.items():
        if name in aside:
            events += failure_events(name, sources.get(name, []), found)
        else:
            events += pace_events(name, found)
    return events


def failure_events(dlq: str, sources: list[Queue], series: Series) -> list[Event]:
    """Each stretch in which a failed queue grew becomes one event, stamped at its end."""
    events, grew, last = [], 0.0, None
    names = join([queue.name for queue in sources]) if sources else dlq
    limits = {queue.max_receives for queue in sources}
    tries = f"tried {limits.pop()} times" if len(limits) == 1 else "tried as often as allowed"
    gap = timedelta(minutes=30)
    previous = next((value for value in series.waiting if value is not None), None)
    start: datetime | None = None

    def close():
        count = round(grew)
        if count > 0 and start is not None and last is not None:
            took = f"Over {duration((last - start).total_seconds())}" if last > start else f"Set aside in {dlq}"
            events.append(
                Event(
                    at=last,
                    what=f"{plural(count, 'message')} failed in {names}",
                    more=took,
                    source=MEASURED,
                    detail=f"Each one was {tries}, then set aside in {dlq}. Open the queue to read them.",
                    raw=f"CloudWatch: ApproximateNumberOfMessagesVisible, {dlq}",
                    problem=True,
                    queue=f"{names} {dlq}",
                )
            )

    for time, value in zip(series.times, series.waiting, strict=True):
        if value is None:
            continue
        if previous is not None and value > previous:
            if last is not None and time - last > gap:
                close()
                grew, start = 0.0, None
            start = start or time
            grew += value - previous
            last = time
        previous = value
    close()
    return events


def pace_events(name: str, series: Series) -> list[Event]:
    """Falling behind and catching up. A state must hold for two points, so one odd
    measurement doesn't fill the log."""
    events, slow, streak = [], False, 0
    points = list(zip(series.times, series.sent, series.deleted, strict=True))[:-1]  # the newest is still filling
    for i, (_, sent, done) in enumerate(points):
        behind = sent / series.minutes >= 1 and done < sent * 0.8
        streak = streak + 1 if behind != slow else 0
        if streak < 2:
            continue
        slow, streak = behind, 0
        began = points[i - 1][0]
        earlier = [d for _, _, d in points[max(0, i - 7) : i - 1]]
        usual = round(sum(earlier) / (len(earlier) * series.minutes)) if earlier else 0
        pace = round(done / series.minutes)
        if slow:
            more = (
                f"Finished went from {usual:,} to {pace:,} a minute"
                if usual > pace
                else f"Only {pace:,} finished a minute"
            )
            events.append(
                Event(
                    at=began,
                    what=f"{name} started falling behind",
                    more=more,
                    source=MEASURED,
                    detail=f"{round(sent / series.minutes):,} a minute were arriving, more than were finished.",
                    raw=f"CloudWatch: NumberOfMessagesDeleted, {name}",
                    problem=True,
                    queue=name,
                )
            )
        else:
            events.append(
                Event(
                    at=began,
                    what=f"{name} caught up",
                    more=f"Finishing {pace:,} a minute" if pace else "Nothing left to do",
                    source=MEASURED,
                    detail="It is finishing messages as fast as they arrive again.",
                    raw=f"CloudWatch: NumberOfMessagesDeleted, {name}",
                    queue=name,
                )
            )
    return events


# Chart ---------------------------------------------------------------------------------


@dataclass
class Chart:
    """The last hour of one queue, as SVG paths in a 600 by 170 box."""

    arriving: str
    finished: str
    gap: str
    middle: str
    points: list[list] = field(default_factory=list)  # [time, arriving, finished], for the tooltip


def draw(series: Series, late: bool) -> Chart:
    keep = len(series.times) - METRIC_LAG
    times = series.times[:keep]
    sent = smooth([value / series.minutes for value in series.sent[:keep]])
    done = smooth([value / series.minutes for value in series.deleted[:keep]])
    top = max(10.0, *(value * 1.25 for value in sent + done))
    x = lambda i: round(i * 600 / max(1, keep - 1), 1)  # noqa: E731
    y = lambda value: round(169 - value / top * 165, 1)  # noqa: E731
    line = lambda values: "M" + "L".join(f"{x(i)} {y(value)}" for i, value in enumerate(values))  # noqa: E731
    back = "L".join(f"{x(i)} {y(done[i])}" for i in range(keep - 1, -1, -1))
    return Chart(
        arriving=line(sent),
        finished=line(done),
        gap=f"{line(sent)}L{back}Z" if late else "",
        middle=f"{round(top / 2):,} a minute",
        points=[[time.isoformat(), round(a), round(b)] for time, a, b in zip(times, sent, done, strict=True)],
    )


def smooth(values: list[float]) -> list[float]:
    """Average neighbours: single minutes jump around and hide the shape."""
    return [sum(values[max(0, i - 1) : i + 2]) / len(values[max(0, i - 1) : i + 2]) for i in range(len(values))]
