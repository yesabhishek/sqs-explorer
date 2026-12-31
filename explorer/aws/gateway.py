"""The real AWS account."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cached_property
from itertools import islice
from threading import Lock

import boto3
import botocore.loaders
import botocore.session
from botocore.config import Config
from django.conf import settings

from .errors import DENIED, explained
from .types import (
    AwsError,
    Change,
    Gap,
    Links,
    Look,
    Message,
    Metrics,
    NewQueue,
    Partial,
    Party,
    Queue,
    Series,
    Transfer,
)

TRANSFER_WINDOW = timedelta(minutes=15)
MAX_BATCH_BYTES = 1024 * 1024
MAX_PAGES = 30
WORKERS = 10
CONFIG = Config(
    connect_timeout=5,
    read_timeout=25,
    max_pool_connections=WORKERS,
    retries={"mode": "standard", "max_attempts": 4},
    user_agent_extra="sqs-explorer/2",
)
# CloudTrail allows two lookups a second, so let botocore slow itself down.
PATIENT = CONFIG.merge(Config(retries={"mode": "adaptive", "max_attempts": 8}))
# Reading the service definitions is the slow part of making a client, so share them.
LOADER = botocore.loaders.create_loader()

SQS_CHANGES = ["CreateQueue", "DeleteQueue", "SetQueueAttributes", "PurgeQueue", "StartMessageMoveTask"]
LAMBDA_CHANGES = [
    "UpdateFunctionCode20150331v2",
    "UpdateFunctionConfiguration20150331v2",
    "PutFunctionConcurrency20171031",
    "DeleteFunctionConcurrency20171031",
    "CreateEventSourceMapping20150331",
    "UpdateEventSourceMapping20150331",
    "DeleteEventSourceMapping20150331",
]
SERVICE_NAMES = {"s3": "S3 bucket", "sns": "SNS topic", "events": "EventBridge rule"}


@dataclass(frozen=True)
class Credentials:
    access_key: str
    secret_key: str
    region: str
    token: str = ""


def chunks[T](items: list[T], size: int) -> Iterator[list[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def last_part(arn: str) -> str:
    return re.split(r"[:/]", arn)[-1]


def from_millis(value: str | None) -> datetime | None:
    return datetime.fromtimestamp(int(value) / 1000, UTC) if value else None


def readable_sender(sender_id: str) -> str:
    """'AROAEXAMPLE:checkout-api' is a role session; the part after the colon names it."""
    if ":" in sender_id:
        return sender_id.rsplit(":", 1)[-1]
    if sender_id.isdigit():
        return "the account owner"
    return "another AWS account or user" if sender_id else "an unknown sender"


def fill(template: str, index: int) -> str:
    """Fill the placeholders that make bulk copies differ. Not str.format: bodies are full of braces."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return template.replace("{index}", str(index)).replace("{uuid}", str(uuid.uuid4())).replace("{timestamp}", now)


def batches(bodies: Iterable[str]) -> Iterator[list[str]]:
    """Group bodies the way SQS wants them: ten at most, one megabyte at most."""
    batch: list[str] = []
    size = 0
    for body in bodies:
        weight = len(body.encode())
        if batch and (len(batch) == 10 or size + weight > MAX_BATCH_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(body)
        size += weight
    if batch:
        yield batch


class AwsGateway:
    def __init__(self, credentials: Credentials):
        self.credentials = credentials
        self._clients: dict[str, object] = {}
        self._lock = Lock()  # boto3 sessions can't make two clients at once

    # Clients ---------------------------------------------------------------------------

    @cached_property
    def _session(self) -> boto3.Session:
        core = botocore.session.get_session()
        core.register_component("data_loader", LOADER)
        return boto3.Session(
            aws_access_key_id=self.credentials.access_key,
            aws_secret_access_key=self.credentials.secret_key,
            aws_session_token=self.credentials.token or None,
            region_name=self.credentials.region,
            botocore_session=core,
        )

    @cached_property
    def sqs(self):
        return self._client("sqs")

    def _client(self, name: str, config: Config = CONFIG):
        with self._lock:
            if name not in self._clients:
                self._clients[name] = self._session.client(name, config=config)
            return self._clients[name]

    # Reading ---------------------------------------------------------------------------

    def check(self) -> str:
        """Prove the keys work. Returns the account number."""
        with explained("sqs:ListQueues"):
            self.sqs.list_queues(MaxResults=1)
        with explained("sts:GetCallerIdentity"):
            return self._client("sts").get_caller_identity()["Account"]

    def queues(self) -> tuple[list[Queue], int]:
        """Every queue, up to the MAX_QUEUES setting, and how many there are in all."""
        with explained("sqs:ListQueues"):
            # Without MaxResults, SQS stops at 1,000 and never says there are more.
            pages = self.sqs.get_paginator("list_queues").paginate(PaginationConfig={"PageSize": 1000})
            urls = [url for page in pages for url in page.get("QueueUrls", [])]
        with ThreadPoolExecutor(WORKERS) as pool:
            found = list(pool.map(self._describe_if_exists, urls[: settings.MAX_QUEUES]))
        return [queue for queue in found if queue], len(urls)

    def _describe_if_exists(self, url: str) -> Queue | None:
        """A queue can be listed for a minute after it is deleted."""
        try:
            return self._describe(url)
        except AwsError as error:
            if error.code in {"QueueDoesNotExist", "NonExistentQueue"}:
                return None
            raise

    def _describe(self, url: str) -> Queue:
        with explained("sqs:GetQueueAttributes"):
            got = self.sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["All"]).get("Attributes", {})
        redrive = json.loads(got.get("RedrivePolicy") or "{}")
        number = lambda key, default=0: int(got.get(key, default))  # noqa: E731
        return Queue(
            name=url.rsplit("/", 1)[-1],
            url=url,
            arn=got.get("QueueArn", ""),
            waiting=number("ApproximateNumberOfMessages"),
            busy=number("ApproximateNumberOfMessagesNotVisible"),
            delayed=number("ApproximateNumberOfMessagesDelayed"),
            visibility=number("VisibilityTimeout", 30),
            retention=number("MessageRetentionPeriod", 345600),
            delay=number("DelaySeconds"),
            wait_time=number("ReceiveMessageWaitTimeSeconds"),
            max_size=number("MaximumMessageSize", 262144),
            max_receives=int(redrive["maxReceiveCount"]) if redrive.get("maxReceiveCount") else None,
            dlq_arn=redrive.get("deadLetterTargetArn", ""),
            policy=got.get("Policy", ""),
        )

    def queue(self, name: str) -> Queue:
        with explained("sqs:GetQueueUrl"):
            url = self.sqs.get_queue_url(QueueName=name)["QueueUrl"]
        return self._describe(url)

    def series(self, wanted: dict[str, Metrics], *, hours: int, minutes: int) -> Partial[dict[str, Series]]:
        """`wanted` maps queue names to the measurements to fetch. AWS charges for each one."""
        end = datetime.now(UTC).replace(second=0, microsecond=0)
        end -= timedelta(minutes=end.minute % minutes)
        count = hours * 60 // minutes
        times = [end - timedelta(minutes=minutes * (count - i)) for i in range(count)]
        slot = {time: i for i, time in enumerate(times)}
        result = {name: Series.blank(times, minutes) for name in wanted}
        queries, target = [], {}
        for n, (name, metrics) in enumerate(wanted.items()):
            for metric in metrics:
                query_id = f"{metric}_{n}"
                target[query_id] = getattr(result[name], metric)
                queries.append(metric_query(query_id, name, metric, minutes * 60))

        def fetch():
            pages = self._client("cloudwatch").get_paginator("get_metric_data")
            for group in chunks(queries, 500):
                with explained("cloudwatch:GetMetricData"):
                    for page in pages.paginate(MetricDataQueries=group, StartTime=times[0], EndTime=end):
                        for found in page["MetricDataResults"]:
                            for time, value in zip(found["Timestamps"], found["Values"], strict=False):
                                index = slot.get(time.astimezone(UTC))
                                if index is not None:
                                    target[found["Id"]][index] = value

        gaps = optional(fetch)
        return Partial({} if gaps else result, gaps)

    def links(self, queues: list[Queue]) -> Partial[dict[str, Links]]:
        """Work out who sends to each queue and who reads it, from what AWS will tell us."""
        by_arn = {queue.arn: Links() for queue in queues}
        gaps: list[Gap] = []

        def add(arn: str, role: str, party: Party):
            if arn in by_arn and party not in getattr(by_arn[arn], role):
                getattr(by_arn[arn], role).append(party)

        def functions():
            with explained("lambda:ListEventSourceMappings"):
                pages = self._client("lambda").get_paginator("list_event_source_mappings")
                for page in pages.paginate(PaginationConfig={"MaxItems": 100 * MAX_PAGES}):
                    for item in page["EventSourceMappings"]:
                        # The ARN may end in :alias, so take the part after ":function:".
                        name = item.get("FunctionArn", "").split(":function:")[-1].split(":")[0]
                        state = item.get("State", "")
                        off = state in {"Disabled", "Disabling"}
                        kind = "Lambda function, turned off" if off else "Lambda function"
                        add(item.get("EventSourceArn", ""), "readers", Party(name, kind))

        def topics():
            with explained("sns:ListSubscriptions"):
                pages = self._client("sns").get_paginator("list_subscriptions")
                for page in pages.paginate(PaginationConfig={"MaxItems": 100 * MAX_PAGES}):
                    for item in page["Subscriptions"]:
                        if item["Protocol"] == "sqs":
                            add(item["Endpoint"], "senders", Party(last_part(item["TopicArn"]), "SNS topic"))

        def rules():
            client = self._client("events")

            def one(queue: Queue):
                with explained("events:ListRuleNamesByTarget"):
                    found = client.list_rule_names_by_target(TargetArn=queue.arn)["RuleNames"]
                return queue.arn, found

            with ThreadPoolExecutor(5) as pool:
                for arn, names in pool.map(one, queues):
                    for name in names:
                        add(arn, "senders", Party(name, "EventBridge rule"))

        for lookup in (functions, topics, rules):
            gaps += optional(lookup)
        for queue in queues:
            for party in senders_in_policy(queue.policy):
                add(queue.arn, "senders", party)
        return Partial({queue.name: by_arn[queue.arn] for queue in queues}, gaps)

    def changes(self) -> Partial[list[Change]]:
        """Who changed what in the last day.

        Asked for by event name, because asking for everything from SQS returns every read
        too, this app's own included.
        """
        found: list[Change] = []

        def lookup():
            client = self._client("cloudtrail", PATIENT)
            start = datetime.now(UTC) - timedelta(days=1)
            for name in SQS_CHANGES + LAMBDA_CHANGES:
                with explained("cloudtrail:LookupEvents"):
                    page = client.lookup_events(
                        LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": name}],
                        StartTime=start,
                        MaxResults=50,
                    )
                found.extend(change for event in page["Events"] if (change := read_change(event)))

        gaps = optional(lookup)
        return Partial(sorted(found, key=lambda change: change.at, reverse=True), gaps)

    def transfers(self) -> Partial[list[Transfer] | None]:
        """Single sends, receives and deletes. None when the account doesn't record them."""
        found: list[Transfer] = []
        groups: list[str] = []

        def lookup():
            with explained("cloudtrail:DescribeTrails"):
                trails = self._client("cloudtrail").describe_trails()["trailList"]
            for trail in trails:
                if arn := trail.get("CloudWatchLogsLogGroupArn"):
                    groups.append(arn.split(":log-group:")[-1].removesuffix(":*"))
            if not groups:
                return
            pages = self._client("logs").get_paginator("filter_log_events")
            start = int((datetime.now(UTC) - TRANSFER_WINDOW).timestamp() * 1000)
            names = " || ".join(
                f'($.eventName = "{name}*")' for name in ("SendMessage", "ReceiveMessage", "DeleteMessage")
            )
            pattern = f'{{ ($.eventSource = "sqs.amazonaws.com") && ({names}) }}'
            with explained("logs:FilterLogEvents"):
                results = pages.paginate(
                    logGroupName=groups[0], startTime=start, filterPattern=pattern, startFromHead=False
                )
                # Quiet stretches come back as empty pages, so count pages, not events.
                for page in islice(results, 10):
                    found.extend(read_transfer(event["message"]) for event in page["events"])

        gaps = optional(lookup)
        rows = [transfer for transfer in found if transfer]
        rows.sort(key=lambda transfer: transfer.at, reverse=True)
        return Partial(rows or None, gaps)

    # Messages --------------------------------------------------------------------------

    def look(self, queue: Queue, seen: set[str]) -> Look:
        """Read up to ten messages that aren't in `seen`, then hand them straight back.

        SQS has no way to read without receiving, and each receive counts as a try. So
        this holds messages only while it reads, and callers run it only when asked.
        """
        got: dict[str, Message] = {}
        try:
            for _ in range(4):
                with explained("sqs:ReceiveMessage"):
                    batch = self.sqs.receive_message(
                        QueueUrl=queue.url,
                        MaxNumberOfMessages=10,
                        VisibilityTimeout=15,
                        WaitTimeSeconds=1,
                        MessageSystemAttributeNames=["All"],
                        MessageAttributeNames=["All"],
                    ).get("Messages", [])
                got |= {raw["MessageId"]: read_message(raw) for raw in batch}
                if not batch or len(got.keys() - seen) >= 10:
                    break
        finally:
            self._release(queue, [message.receipt for message in got.values()])
        limit = queue.max_receives
        return Look(
            new=[message for message in got.values() if message.id not in seen],
            last_try=sum(1 for message in got.values() if limit and message.tries >= limit),
        )

    def _release(self, queue: Queue, receipts: list[str]):
        for group in chunks(receipts, 10):
            entries = [
                {"Id": str(i), "ReceiptHandle": receipt, "VisibilityTimeout": 0} for i, receipt in enumerate(group)
            ]
            # Without this permission they come back by themselves after 15 seconds.
            optional(lambda entries=entries: self._change_visibility(queue, entries))

    def _change_visibility(self, queue: Queue, entries: list[dict]):
        with explained("sqs:ChangeMessageVisibility"):
            self.sqs.change_message_visibility_batch(QueueUrl=queue.url, Entries=entries)

    def send(self, queue: Queue, body: str, *, copies: int, delay: int, group: str) -> int:
        """Send `copies` of `body`. Returns how many SQS accepted."""
        bodies = (fill(body, i + 1) if copies > 1 else body for i in range(copies))

        def one(batch: list[str]) -> int:
            entries = []
            for i, text in enumerate(batch):
                entry = {"Id": str(i), "MessageBody": text}
                if queue.fifo:
                    # A FIFO queue drops repeats and takes no delay per message.
                    entry |= {
                        "MessageGroupId": group or "default",
                        "MessageDeduplicationId": str(uuid.uuid4()),
                    }
                elif delay:
                    entry["DelaySeconds"] = delay
                entries.append(entry)
            with explained("sqs:SendMessage"):
                reply = self.sqs.send_message_batch(QueueUrl=queue.url, Entries=entries)
            if (failed := reply.get("Failed")) and not reply.get("Successful"):
                raise AwsError(failed[0].get("Message") or "SQS refused the message.")
            return len(reply.get("Successful", []))

        # Parallel sends would scramble the order of a FIFO queue.
        with ThreadPoolExecutor(1 if queue.fifo else WORKERS) as pool:
            return sum(pool.map(one, batches(bodies)))

    def delete_message(self, queue: Queue, receipt: str) -> None:
        with explained("sqs:DeleteMessage"):
            self.sqs.delete_message(QueueUrl=queue.url, ReceiptHandle=receipt)

    # Queues ----------------------------------------------------------------------------

    def create(self, new: NewQueue) -> str:
        fifo = new.name.endswith(".fifo")
        shared = {"FifoQueue": "true", "ContentBasedDeduplication": "true"} if fifo else {}
        attributes = shared | {
            "VisibilityTimeout": str(new.visibility),
            "MessageRetentionPeriod": str(new.retention),
            "DelaySeconds": str(new.delay),
        }
        with explained("sqs:CreateQueue"):
            if new.max_receives:
                # Keep failures for the full 14 days: their clock started when first sent.
                kept = shared | {"MessageRetentionPeriod": "1209600"}
                url = self.sqs.create_queue(QueueName=failed_name(new.name), Attributes=kept)["QueueUrl"]
                attributes["RedrivePolicy"] = json.dumps(
                    {"deadLetterTargetArn": self._describe(url).arn, "maxReceiveCount": new.max_receives}
                )
            self.sqs.create_queue(QueueName=new.name, Attributes=attributes)
        return new.name

    def delete(self, queue: Queue) -> None:
        with explained("sqs:DeleteQueue"):
            self.sqs.delete_queue(QueueUrl=queue.url)

    def empty(self, queue: Queue) -> None:
        with explained("sqs:PurgeQueue"):
            self.sqs.purge_queue(QueueUrl=queue.url)

    def retry(self, queue: Queue, dlq: Queue) -> None:
        with explained("sqs:StartMessageMoveTask"):
            # No destination: each message returns to the queue it came from, which matters
            # when several queues share one failed queue.
            self.sqs.start_message_move_task(SourceArn=dlq.arn)


def optional(call: Callable[[], None]) -> list[Gap]:
    """Run something the app can live without, and note what went wrong if it fails."""
    try:
        call()
    except AwsError as error:
        return [Gap(error.action, error.message, denied=error.code in DENIED)]
    return []


METRICS = {
    "sent": ("NumberOfMessagesSent", "Sum"),
    "deleted": ("NumberOfMessagesDeleted", "Sum"),
    "waiting": ("ApproximateNumberOfMessagesVisible", "Maximum"),
    "oldest": ("ApproximateAgeOfOldestMessage", "Maximum"),
}


def metric_query(query_id: str, queue: str, metric: str, seconds: int) -> dict:
    name, stat = METRICS[metric]
    dimensions = [{"Name": "QueueName", "Value": queue}]
    source = {"Namespace": "AWS/SQS", "MetricName": name, "Dimensions": dimensions}
    return {"Id": query_id, "MetricStat": {"Metric": source, "Period": seconds, "Stat": stat}, "ReturnData": True}


def failed_name(name: str) -> str:
    return f"{name.removesuffix('.fifo')}-failed{'.fifo' if name.endswith('.fifo') else ''}"


def read_message(raw: dict) -> Message:
    system = raw.get("Attributes", {})
    return Message(
        id=raw["MessageId"],
        body=raw.get("Body", ""),
        receipt=raw["ReceiptHandle"],
        sent_at=from_millis(system.get("SentTimestamp")),
        first_received_at=from_millis(system.get("ApproximateFirstReceiveTimestamp")),
        tries=int(system.get("ApproximateReceiveCount", 1)),
        sender=readable_sender(system.get("SenderId", "")),
        group=system.get("MessageGroupId", ""),
        attributes=tuple(
            (name, value.get("StringValue") or "Binary data")
            for name, value in sorted(raw.get("MessageAttributes", {}).items())
        ),
    )


def senders_in_policy(policy: str) -> list[Party]:
    """Services a queue's access policy lets in, such as an S3 bucket that posts events."""
    try:
        statements = json.loads(policy or "{}").get("Statement", [])
    except ValueError:
        return []
    found = []
    for statement in statements if isinstance(statements, list) else [statements]:
        if statement.get("Effect") != "Allow":
            continue
        for conditions in statement.get("Condition", {}).values():
            for key, values in conditions.items():
                if key.lower() != "aws:sourcearn":
                    continue
                for arn in values if isinstance(values, list) else [values]:
                    service = arn.split(":")[2] if arn.count(":") >= 5 else ""
                    if service in SERVICE_NAMES and "*" not in last_part(arn):
                        found.append(Party(last_part(arn), SERVICE_NAMES[service]))
    return found


def identity(record: dict) -> str:
    who = record.get("userIdentity", {})
    if who.get("type") == "Root":
        return "the account owner"
    return who.get("userName") or last_part(who.get("arn", "")) or who.get("invokedBy") or "someone"


def when(record: dict) -> datetime:
    return datetime.fromisoformat(record["eventTime"].replace("Z", "+00:00"))


def read_change(event: dict) -> Change | None:
    """Make sense of one CloudTrail record. None if it failed or names nothing we know."""
    record = json.loads(event["CloudTrailEvent"])
    if record.get("errorCode"):
        return None
    asked = record.get("requestParameters") or {}
    answered = record.get("responseElements") or {}
    name = re.sub(r"20\d{6}(v\d+)?$", "", event["EventName"])
    queue = asked.get("queueName") or last_part(asked.get("queueUrl") or asked.get("sourceArn") or "")
    source = asked.get("eventSourceArn") or answered.get("eventSourceArn") or ""
    if ":sqs:" in source:
        queue = last_part(source)
    function = asked.get("functionName") or answered.get("functionArn") or ""
    function = function.split(":function:")[-1].split(":")[0]
    target = function or queue
    if not target:
        return None
    return Change(
        at=when(record),
        who=identity(record),
        event=name,
        target=target,
        queues=(queue,) if queue else (),
        detail=change_detail(name, asked),
    )


# What people call the settings, for the ones worth spelling out.
SETTINGS = {
    "VisibilityTimeout": "time to finish a message: {} seconds",
    "MessageRetentionPeriod": "messages kept for: {} seconds",
    "DelaySeconds": "delay on new messages: {} seconds",
    "RedrivePolicy": "when messages are set aside",
    "Policy": "who may use it",
}


def change_detail(event: str, asked: dict) -> str:
    if event == "SetQueueAttributes":
        found = [SETTINGS.get(key, key).format(value) for key, value in (asked.get("attributes") or {}).items()]
        return "; ".join(found)
    if event == "PutFunctionConcurrency" and "reservedConcurrentExecutions" in asked:
        return f"copies allowed at once: {asked['reservedConcurrentExecutions']}"
    if event == "UpdateEventSourceMapping":
        found = []
        if "enabled" in asked:
            found.append("reading from the queue: " + ("on" if asked["enabled"] else "off"))
        if "batchSize" in asked:
            found.append(f"messages per run: {asked['batchSize']}")
        if limit := (asked.get("scalingConfig") or {}).get("maximumConcurrency"):
            found.append(f"copies allowed at once: {limit}")
        return "; ".join(found)
    if event == "UpdateFunctionConfiguration":
        found = [f"{key}: {asked[key]}" for key in ("timeout", "memorySize") if key in asked]
        return "; ".join(found)
    return ""


def read_transfer(message: str) -> Transfer | None:
    try:
        record = json.loads(message)
        if record.get("errorCode"):
            return None
        asked = record.get("requestParameters") or {}
        answered = record.get("responseElements") or {}
        return Transfer(
            at=when(record),
            who=identity(record),
            event=record["eventName"].removesuffix("Batch"),
            queue=last_part(asked.get("queueUrl", "")),
            message_id=answered.get("messageId", ""),
        )
    except (ValueError, KeyError):
        return None
