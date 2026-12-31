"""The plain data the rest of the app works with. Nothing here knows about boto3."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

# Which measurements to ask for: any of the list fields of Series.
Metrics = tuple[str, ...]


class AwsError(Exception):
    """An AWS call failed. The message is written for the person using the app."""

    def __init__(self, message: str, *, code: str = "", action: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.action = action


@dataclass(frozen=True)
class Queue:
    name: str
    url: str
    arn: str
    waiting: int = 0
    busy: int = 0
    delayed: int = 0
    visibility: int = 30
    retention: int = 345600
    delay: int = 0
    wait_time: int = 0
    max_size: int = 262144
    max_receives: int | None = None
    dlq_arn: str = ""
    policy: str = ""

    @property
    def fifo(self) -> bool:
        return self.name.endswith(".fifo")

    @property
    def kind(self) -> str:
        return "Strict order (FIFO)" if self.fifo else "Any order"

    @property
    def dlq_name(self) -> str:
        return self.dlq_arn.rsplit(":", 1)[-1] if self.dlq_arn else ""


@dataclass(frozen=True)
class Party:
    """Something that sends to a queue or processes what is in it."""

    name: str
    kind: str


@dataclass
class Links:
    senders: list[Party] = field(default_factory=list)
    readers: list[Party] = field(default_factory=list)


@dataclass
class Series:
    """What CloudWatch recorded for one queue. All lists line up with `times`, oldest first."""

    times: list[datetime]
    minutes: int  # how long each point covers
    sent: list[float]
    deleted: list[float]
    waiting: list[float | None]
    oldest: list[float | None]  # age of the oldest message, in seconds

    @classmethod
    def blank(cls, times: list[datetime], minutes: int) -> Series:
        size = len(times)
        return cls(times, minutes, [0.0] * size, [0.0] * size, [None] * size, [None] * size)


@dataclass(frozen=True)
class Message:
    id: str
    body: str
    receipt: str
    sent_at: datetime | None = None
    first_received_at: datetime | None = None
    tries: int = 1
    sender: str = ""
    group: str = ""
    attributes: tuple[tuple[str, str], ...] = ()


@dataclass
class Look:
    """What one look at a queue brought back."""

    new: list[Message]
    last_try: int = 0  # messages, seen before or not, that this look left without another try


@dataclass(frozen=True)
class Change:
    """Someone, or something, changed a queue or what reads it."""

    at: datetime
    who: str
    event: str  # the CloudTrail event name
    target: str  # queue or function name
    queues: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class Transfer:
    """One send, receive or delete, from CloudTrail data events."""

    at: datetime
    who: str
    event: str
    queue: str
    message_id: str = ""


@dataclass(frozen=True)
class Gap:
    """Something AWS would not tell us, and why."""

    action: str
    message: str
    denied: bool = False


@dataclass
class Partial[T]:
    """A result that may be missing pieces."""

    data: T
    gaps: list[Gap] = field(default_factory=list)


@dataclass(frozen=True)
class NewQueue:
    name: str
    visibility: int = 30
    retention: int = 345600
    delay: int = 0
    max_receives: int = 0  # 0 means failed messages are not set aside


class Gateway(Protocol):
    """What an account can do. AwsGateway is the real one, DemoGateway the sample one."""

    def check(self) -> str: ...
    def queues(self) -> tuple[list[Queue], int]: ...
    def queue(self, name: str) -> Queue: ...
    def series(self, wanted: dict[str, Metrics], *, hours: int, minutes: int) -> Partial[dict[str, Series]]: ...
    def links(self, queues: list[Queue]) -> Partial[dict[str, Links]]: ...
    def changes(self) -> Partial[list[Change]]: ...
    def transfers(self) -> Partial[list[Transfer] | None]: ...
    def look(self, queue: Queue, seen: set[str]) -> Look: ...
    def send(self, queue: Queue, body: str, *, copies: int, delay: int, group: str) -> int: ...
    def create(self, new: NewQueue) -> str: ...
    def delete(self, queue: Queue) -> None: ...
    def empty(self, queue: Queue) -> None: ...
    def retry(self, queue: Queue, dlq: Queue) -> None: ...
    def delete_message(self, queue: Queue, receipt: str) -> None: ...
