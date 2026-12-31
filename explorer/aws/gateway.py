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

MAX_PAGES = 30
WORKERS = 10
CONFIG = Config(
    connect_timeout=5,
    read_timeout=25,
    max_pool_connections=WORKERS,
    retries={"mode": "standard", "max_attempts": 4},
    user_agent_extra="sqs-explorer/2",
)
# Reading the service definitions is the slow part of making a client, so share them.
LOADER = botocore.loaders.create_loader()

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


    # Messages --------------------------------------------------------------------------


    # Queues ----------------------------------------------------------------------------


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
