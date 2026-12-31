"""One connected account: the gateway to it, what we remember about it, and what we did."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from threading import Lock

from django.core.cache import cache

from . import insights
from .aws.demo import DemoGateway
from .aws.gateway import AwsGateway, Credentials
from .aws.regions import short_name
from .aws.types import Gap, Gateway, Links, Look, NewQueue, Partial, Party, Queue, Transfer

# How long each kind of answer stays fresh, in seconds.
QUEUES_FOR, CHANGES_FOR, LINKS_FOR, LOG_FOR = 5, 300, 600, 60 * 60 * 12
IDLE = 60 * 15  # forget keys held in memory after this long without use

_gateways: dict[str, tuple[AwsGateway, float]] = {}
_lock = Lock()


def _gateway(key: str, credentials: Credentials) -> AwsGateway:
    """Reuse a gateway between requests: building its clients is slow."""
    now = time.monotonic()
    with _lock:
        for old in [k for k, (_, used) in _gateways.items() if now - used > IDLE]:
            del _gateways[old]
        gateway = _gateways[key][0] if key in _gateways else AwsGateway(credentials)
        _gateways[key] = (gateway, now)
    return gateway


@dataclass
class Flow:
    lanes: list[insights.Lane]
    title: str
    summary: str
    total: int
    shown: int
    gaps: list[Gap] = field(default_factory=list)


@dataclass
class Activity:
    events: list[insights.Event]
    gaps: list[Gap]
    has_message_log: bool


class Account:
    def __init__(self, connection: dict):
        self.id: str = connection["id"]
        self.name: str = connection["name"]
        self.region: str = connection["region"]
        self.demo: bool = connection.get("demo", False)
        self.gateway: Gateway
        if self.demo:
            self.key = f"demo-{self.id}"
            self.gateway = DemoGateway(self.id)
        else:
            credentials = Credentials(
                connection["access_key"], connection["secret_key"], self.region, connection.get("token", "")
            )
            packed = "\0".join((credentials.access_key, credentials.secret_key, credentials.region, credentials.token))
            self.key = hashlib.sha256(packed.encode()).hexdigest()
            self.gateway = _gateway(self.key, credentials)

    @property
    def region_name(self) -> str:
        return short_name(self.region)

    def forget(self):
        """Drop everything held in memory for this account."""
        with _lock:
            _gateways.pop(self.key, None)
        for name in ("queues", "pace", "links", "changes", "transfers", "day", "log"):
            cache.delete(f"{self.key}:{name}")

    # Remembering -----------------------------------------------------------------------

    def _recall[T](self, name: str, seconds: int, fetch: Callable[[], T]) -> T:
        if self.demo:
            return fetch()
        key = f"{self.key}:{name}"
        found = cache.get(key)
        if found is None:
            found = fetch()
            cache.set(key, found, seconds)
        return found

    def ready(self, *names: str) -> bool:
        """Whether a page can be drawn without waiting for AWS."""
        return self.demo or all(cache.get(f"{self.key}:{name}") is not None for name in names)

    def _changed(self):
        cache.delete(f"{self.key}:queues")

    def _log(self, what: str, more: str, call: str, queue: str):
        event = insights.Event(
            at=datetime.now(UTC),
            what=f"You {what}",
            more=more,
            source=insights.YOU,
            detail="Done from SQS Explorer. This app remembers what you did until it restarts.",
            raw=call,
            queue=queue,
        )
        key = f"{self.key}:log"
        cache.set(key, [event, *(cache.get(key) or [])][:200], LOG_FOR)

    # Reading ---------------------------------------------------------------------------

    def queues(self) -> list[Queue]:
        return self._recall("queues", QUEUES_FOR, self.gateway.queues)[0]

    def total(self) -> int:
        return self._recall("queues", QUEUES_FOR, self.gateway.queues)[1]

    def _pace(self, queues: list[Queue]) -> Partial:
        """The last hour, minute by minute. AWS charges per measurement, so big accounts
        refresh less often and failed queues are left out."""
        aside = insights.dead_letter_names(queues)
        wanted = {queue.name: ("sent", "deleted", "oldest") for queue in queues if queue.name not in aside}
        seconds = 60 * (1 + len(wanted) // 50)
        return self._recall("pace", seconds, lambda: self.gateway.series(wanted, hours=1, minutes=1))

    def _links(self, queues: list[Queue]) -> Partial:
        return self._recall("links", LINKS_FOR, lambda: self.gateway.links(queues))

    def _transfers(self) -> Partial:
        return self._recall("transfers", 60, self.gateway.transfers)

    def _changes(self) -> Partial:
        return self._recall("changes", CHANGES_FOR, self.gateway.changes)

    def flow(self) -> Flow:
        queues = self.queues()
        with ThreadPoolExecutor(3) as pool:
            pace, links = pool.submit(self._pace, queues), pool.submit(self._links, queues)
            transfers = pool.submit(self._transfers)
        known = with_apps(links.result().data, transfers.result().data)
        lanes = insights.build_lanes(queues, pace.result().data, known)
        title, summary = insights.headline(lanes)
        # The message log is an extra that most accounts don't have, so its gaps stay on the
        # activity page.
        gaps = pace.result().gaps + links.result().gaps
        return Flow(lanes, title, summary, self.total(), len(queues), gaps)

    def lane(self, name: str) -> tuple[insights.Lane, insights.Explanation, insights.Chart | None] | None:
        flow = self.flow()
        lane = next((lane for lane in flow.lanes if lane.name == name), None)
        if lane is None:
            return None
        series = self._pace(self.queues()).data.get(name)
        changes = self._changes().data if lane.problem else []
        explanation = insights.explain(lane, series, changes, datetime.now(UTC))
        return lane, explanation, insights.draw(series, late=lane.problem) if series else None

    def activity(self) -> Activity:
        queues = self.queues()
        aside = insights.dead_letter_names(queues)
        wanted = {queue.name: ("waiting",) if queue.name in aside else ("sent", "deleted") for queue in queues}
        with ThreadPoolExecutor(4) as pool:
            day = pool.submit(self._recall, "day", 300, lambda: self.gateway.series(wanted, hours=24, minutes=5))
            changes, links = pool.submit(self._changes), pool.submit(self._links, queues)
            transfers = pool.submit(self._transfers)
        readers: dict[str, list[str]] = {}
        for queue, link in links.result().data.items():
            for party in link.readers:
                readers.setdefault(party.name, []).append(queue)
        mine = cache.get(f"{self.key}:log") or []
        history = [
            event
            for event in insights.change_events(changes.result().data, readers)
            if not any(same_action(event, own) for own in mine)
        ]
        recorded = transfers.result().data
        events = mine + history + insights.metric_events(queues, day.result().data)
        events += insights.transfer_events(recorded or [])
        events.sort(key=lambda event: event.at, reverse=True)
        gaps = day.result().gaps + changes.result().gaps + links.result().gaps
        return Activity(events[:500], gaps, recorded is not None)

    def queue(self, name: str) -> Queue:
        return self.gateway.queue(name)

    def sources(self, queue: Queue) -> list[Queue]:
        """The queues that set their failures aside in this one."""
        return [other for other in self.queues() if other.dlq_arn == queue.arn]

    def look(self, queue: Queue, seen: set[str]) -> Look:
        found = self.gateway.look(queue, seen)
        self._changed()
        if found.new:
            self._log(
                f"looked at {insights.plural(len(found.new), 'message')} in {queue.name}",
                "Each look counts as one try",
                "sqs:ReceiveMessage",
                queue.name,
            )
        return found

    # Changing --------------------------------------------------------------------------

    def send(self, queue: Queue, body: str, *, copies: int, delay: int, group: str) -> int:
        sent = self.gateway.send(queue, body, copies=copies, delay=delay, group=group)
        self._changed()
        self._log(
            f"sent {insights.plural(sent, 'message')} to {queue.name}", "From this app", "sqs:SendMessage", queue.name
        )
        return sent

    def retry(self, queue: Queue) -> int:
        """Put a queue's failed messages back. Returns about how many."""
        dlq = self.queue(queue.dlq_name)
        self.gateway.retry(queue, dlq)
        self._changed()
        self._log(
            f"retried {insights.plural(dlq.waiting, 'failed message')} in {queue.name}",
            f"Moved out of {dlq.name}",
            "sqs:StartMessageMoveTask",
            f"{queue.name} {dlq.name}",
        )
        return dlq.waiting

    def delete_message(self, queue: Queue, receipt: str, message_id: str):
        self.gateway.delete_message(queue, receipt)
        self._changed()
        self._log(f"deleted a message from {queue.name}", f"Message {message_id}", "sqs:DeleteMessage", queue.name)

    def create(self, new: NewQueue) -> str:
        name = self.gateway.create(new)
        self._changed()
        cache.delete(f"{self.key}:pace")
        self._log(
            f"created the queue {name}",
            "Strict order (FIFO)" if name.endswith(".fifo") else "Any order",
            "sqs:CreateQueue",
            name,
        )
        return name

    def empty(self, queue: Queue):
        self.gateway.empty(queue)
        self._changed()
        self._log(
            f"emptied {queue.name}",
            f"About {insights.plural(queue.waiting, 'message')} deleted",
            "sqs:PurgeQueue",
            queue.name,
        )

    def delete(self, queue: Queue):
        self.gateway.delete(queue)
        self._changed()
        self._log(f"deleted the queue {queue.name}", "And everything in it", "sqs:DeleteQueue", queue.name)


def same_action(event: insights.Event, own: insights.Event) -> bool:
    """CloudTrail also records what this app does. Show each of those once."""
    return (
        event.raw.rsplit(" ", 1)[-1] == own.raw.rsplit(":", 1)[-1]
        and bool(set(event.queue.split()) & set(own.queue.split()))
        and abs(event.at - own.at) < timedelta(minutes=2)
    )


def with_apps(links: dict[str, Links], transfers: list[Transfer] | None) -> dict[str, Links]:
    """Add the apps seen in the message log, for accounts that record it. Without it, AWS
    has no way to say which app sends to a queue."""
    known = {name: replace(link, senders=[*link.senders], readers=[*link.readers]) for name, link in links.items()}
    for item in transfers or []:
        if item.queue in known:
            role = known[item.queue].senders if item.event == "SendMessage" else known[item.queue].readers
            if all(party.name != item.who for party in role):
                role.append(Party(item.who, "App"))
    return known
