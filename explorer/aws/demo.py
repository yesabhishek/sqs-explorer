"""A made-up account to look around in. It follows the same rules as the real one, and
nothing it does leaves this process."""

from __future__ import annotations

import json
import math
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from django.core.cache import cache

from .types import AwsError, Change, Links, Look, Message, Metrics, NewQueue, Partial, Party, Queue, Series

LIFETIME = 60 * 60 * 2  # the sample account starts over after this long
SLOW_FOR = timedelta(minutes=30)
ACCOUNT = "123456789012"
APP, FUNCTION, TOPIC, BUCKET = "App", "Lambda function", "SNS topic", "S3 bucket"

LINKS = {
    "image-resize": Links([Party("photo-uploads", BUCKET)], [Party("resize-worker", FUNCTION)]),
    "orders": Links([Party("checkout-api", APP)], [Party("order-worker", FUNCTION)]),
    "emails": Links([Party("order-events", TOPIC)], [Party("email-sender", FUNCTION)]),
    "invoices.fifo": Links([Party("checkout-api", APP)], [Party("invoice-worker", APP)]),
    "payments.fifo": Links([Party("checkout-api", APP)], [Party("payment-worker", FUNCTION)]),
    "signups": Links([Party("web-app", APP)], [Party("welcome-worker", FUNCTION)]),
}
# Messages a minute, and the age of the oldest message in seconds.
PACE = {
    "image-resize": (40, 0),
    "orders": (96, 64),
    "emails": (60, 42),
    "invoices.fifo": (6, 120),
    "payments.fifo": (9, 0),
}
PEOPLE = ["Maya R.", "Theo K.", "Ines P.", "Sam O.", "Lena W.", "Arun D."]


def make_queue(name: str, waiting: int = 0, busy: int = 0, dlq: str = "", **settings) -> Queue:
    arn = f"arn:aws:sqs:us-east-1:{ACCOUNT}:"
    return Queue(
        name=name,
        url=f"https://sqs.us-east-1.amazonaws.com/{ACCOUNT}/{name}",
        arn=arn + name,
        waiting=waiting,
        busy=busy,
        dlq_arn=arn + dlq if dlq else "",
        max_receives=3 if dlq else None,
        max_size=1048576,
        **settings,
    )


def starting_queues() -> dict[str, Queue]:
    kept = {"retention": 1209600}
    queues = [
        make_queue("image-resize", 20, 20, "image-resize-failed", visibility=60),
        make_queue("orders", 128, 12, "orders-failed", visibility=120),
        make_queue("emails", 42, 6),
        make_queue("invoices.fifo", 14, 1),
        make_queue("payments.fifo", 0, 2),
        make_queue("signups"),
        make_queue("image-resize-failed", 17, **kept),
        make_queue("orders-failed", 3, **kept),
    ]
    return {queue.name: queue for queue in queues}


@dataclass
class State:
    started: datetime = field(default_factory=lambda: datetime.now(UTC))
    queues: dict[str, Queue] = field(default_factory=starting_queues)
    sent: dict[str, list[Message]] = field(default_factory=dict)
    gone: set[str] = field(default_factory=set)
    emptied: dict[str, datetime] = field(default_factory=dict)

    @property
    def slowed(self) -> datetime:
        return (self.started - SLOW_FOR).replace(second=0, microsecond=0)


class DemoGateway:
    def __init__(self, key: str):
        self.key = f"demo:{key}"
        self.state: State = cache.get(self.key) or State()

    def _save(self):
        cache.set(self.key, self.state, LIFETIME)

    def _now(self, queue: Queue) -> Queue:
        """The queue as it is this second: some counts drift, and image-resize keeps growing."""
        now = datetime.now(UTC)
        if queue.name == "image-resize":
            since = self.state.emptied.get(queue.name, self.state.slowed)
            return replace(queue, waiting=queue.waiting + int((now - since).total_seconds() / 60 * 28))
        if queue.name in PACE and queue.waiting > 20:
            return replace(queue, waiting=queue.waiting + round(4 * math.sin(now.timestamp() / 7)))
        return queue

    # Reading ---------------------------------------------------------------------------

    def check(self) -> str:
        self._save()
        return ACCOUNT

    def queues(self) -> tuple[list[Queue], int]:
        found = [self._now(queue) for queue in self.state.queues.values()]
        return found, len(found)

    def queue(self, name: str) -> Queue:
        if name not in self.state.queues:
            raise AwsError("That queue no longer exists.", code="QueueDoesNotExist")
        return self._now(self.state.queues[name])

    def series(self, wanted: dict[str, Metrics], *, hours: int, minutes: int) -> Partial[dict[str, Series]]:
        end = datetime.now(UTC).replace(second=0, microsecond=0)
        end -= timedelta(minutes=end.minute % minutes)
        count = hours * 60 // minutes
        times = [end - timedelta(minutes=minutes * (count - i)) for i in range(count)]
        result = {}
        for name in wanted:
            series = result[name] = Series.blank(times, minutes)
            pace, age = PACE.get(name, (0, 0)) if name in self.state.queues else (0, 0)
            for i, time in enumerate(times):
                beat = time.timestamp() / 60
                series.sent[i] = round(pace * minutes * (1 + math.sin(beat * 1.7) * 0.05))
                done = 12 if name == "image-resize" and time >= self.state.slowed else pace
                series.deleted[i] = round(done * minutes * (1 + math.sin(beat * 1.3 + 2) * 0.05))
                series.oldest[i] = age or None
                series.waiting[i] = self._failed_at(name, time)
                if name == "image-resize":
                    late = (time - self.state.slowed).total_seconds()
                    series.oldest[i] = max(30.0, late * 0.7)
        return Partial(result)

    def _failed_at(self, name: str, time: datetime) -> float:
        if name == "image-resize-failed":
            share = (time - self.state.slowed) / (SLOW_FOR - timedelta(minutes=12))
            return round(17 * min(1.0, max(0.0, share)))
        if name == "orders-failed":
            return 3 if time >= self.state.started - timedelta(hours=3) else 0
        return 0

    def links(self, queues: list[Queue]) -> Partial[dict[str, Links]]:
        return Partial({queue.name: LINKS.get(queue.name, Links()) for queue in queues})

    def changes(self) -> Partial[list[Change]]:
        start = self.state.started
        return Partial(
            [
                Change(
                    at=self.state.slowed - timedelta(seconds=40),
                    who="dana",
                    event="UpdateEventSourceMapping",
                    target="resize-worker",
                    queues=("image-resize",),
                    detail="copies allowed at once: 5",
                ),
                Change(
                    at=start - timedelta(hours=2, minutes=52),
                    who="dana",
                    event="SetQueueAttributes",
                    target="orders",
                    queues=("orders",),
                    detail="time to finish a message: 120 seconds",
                ),
                Change(
                    at=start - timedelta(hours=5, minutes=20),
                    who="deploy-bot",
                    event="CreateQueue",
                    target="signups",
                    queues=("signups",),
                ),
            ]
        )

    def transfers(self) -> Partial[None]:
        return Partial(None)

    # Messages --------------------------------------------------------------------------

    def look(self, queue: Queue, seen: set[str]) -> Look:
        sent = self.state.sent.get(queue.name, [])
        room = queue.waiting - len(sent)
        samples = (sample(queue, i) for i in range(max(0, room)))
        found = []
        for message in [*reversed(sent), *samples]:
            if message.id not in seen and message.id not in self.state.gone:
                found.append(message)
            if len(found) == 10:
                break
        limit = queue.max_receives
        return Look(found, sum(1 for message in found if limit and message.tries >= limit))

    def send(self, queue: Queue, body: str, *, copies: int, delay: int, group: str) -> int:
        from .gateway import fill

        now = datetime.now(UTC)
        identities = [str(uuid.uuid4()) for _ in range(min(copies, 50))]
        new = [
            Message(
                id=identity,
                body=fill(body, i + 1) if copies > 1 else body,
                receipt=identity,
                sent_at=now,
                first_received_at=now,
                sender="you",
                group=group if queue.fifo else "",
            )
            for i, identity in enumerate(identities)
        ]
        self.state.sent.setdefault(queue.name, []).extend(new)
        self._add(queue.name, copies)
        return copies

    def _add(self, name: str, count: int):
        stored = self.state.queues[name]
        self.state.queues[name] = replace(stored, waiting=max(0, stored.waiting + count))
        self._save()

    def delete_message(self, queue: Queue, receipt: str) -> None:
        self.state.gone.add(receipt)
        self._add(queue.name, -1)

    # Queues ----------------------------------------------------------------------------

    def create(self, new: NewQueue) -> str:
        from .gateway import failed_name

        if new.name in self.state.queues:
            raise AwsError("A queue with that name already exists.", code="QueueNameExists")
        dlq = failed_name(new.name) if new.max_receives else ""
        if dlq:
            self.state.queues[dlq] = make_queue(dlq, retention=1209600)
        queue = make_queue(new.name, dlq=dlq, visibility=new.visibility, retention=new.retention, delay=new.delay)
        self.state.queues[new.name] = replace(queue, max_receives=new.max_receives or None)
        self._save()
        return new.name

    def delete(self, queue: Queue) -> None:
        self.state.queues.pop(queue.name, None)
        self._save()

    def empty(self, queue: Queue) -> None:
        self.state.queues[queue.name] = replace(self.state.queues[queue.name], waiting=0)
        self.state.emptied[queue.name] = datetime.now(UTC)
        self.state.sent.pop(queue.name, None)
        self._save()

    def retry(self, queue: Queue, dlq: Queue) -> None:
        moved = self.state.queues[dlq.name].waiting
        self._add(dlq.name, -moved)
        self._add(queue.name, moved)


def sample(queue: Queue, index: int) -> Message:
    """The same message every time for the same queue and index."""
    number = 1048 - index
    age = timedelta(seconds=12 + index * 28)
    source = queue.name.removesuffix("-failed")
    if source == "image-resize":
        body = {"bucket": "photo-uploads", "photo": f"IMG_{number}.jpg", "width": 1600, "bytes": 184320 + number * 97}
    elif source == "emails":
        body = {"template": "order-receipt", "to": f"customer{number}@example.com", "orderId": number}
    elif source == "invoices.fifo":
        body = {"invoiceId": f"INV-{number}", "amount": 20 + number % 90, "currency": "USD"}
    else:
        status = "refunded" if index % 4 == 2 else "paid"
        person = PEOPLE[index % len(PEOPLE)]
        total = round(20 + number * 7.31 % 120, 2)
        body = {"orderId": number, "status": status, "total": total, "customer": person, "items": 1 + index % 5}
    failed = queue.name.endswith("-failed")
    now = datetime.now(UTC)
    if failed:
        age += timedelta(minutes=4) if source == "image-resize" else timedelta(hours=3)
    identity = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{queue.name}/{index}"))
    senders = LINKS[source].senders if source in LINKS else []
    return Message(
        id=identity,
        body=json.dumps(body),
        receipt=identity,
        sent_at=now - age,
        first_received_at=now - age + timedelta(seconds=11),
        tries=4 if failed else 1 + (index % 4 > 1),
        sender=senders[0].name if senders else "an unknown sender",
        group=f"customer-{index % 3 + 1}" if queue.fifo else "",
    )
