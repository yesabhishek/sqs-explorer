"""The AWS layer, against moto's in-memory AWS."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from django.test import override_settings

from explorer.aws import gateway as module
from explorer.aws.errors import translate
from explorer.aws.types import AwsError, NewQueue, Party

from .conftest import REGION


def url(aws, name):
    return aws.get_queue_url(QueueName=name)["QueueUrl"]


def denied(operation="GetMetricData"):
    return ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, operation)


def test_check_returns_the_account_number(gateway):
    assert gateway.check() == "123456789012"


def test_queue_reads_its_real_settings(gateway):
    queue = gateway.queue("orders")
    assert queue.visibility == 120
    assert queue.max_receives == 3
    assert queue.dlq_name == "orders-failed"


def test_queues_stops_at_the_limit_but_counts_all(gateway):
    with override_settings(MAX_QUEUES=1):
        found, total = gateway.queues()
    assert len(found) == 1
    assert total == 2


def test_missing_queue_has_a_clear_message(gateway):
    with pytest.raises(AwsError, match="no longer exists"):
        gateway.queue("nope")


def test_looking_does_not_hold_messages(gateway, aws):
    aws.send_message(QueueUrl=url(aws, "orders"), MessageBody="hi")
    queue = gateway.queue("orders")
    assert [message.body for message in gateway.look(queue, set()).new] == ["hi"]
    after = gateway.queue("orders")
    assert (after.waiting, after.busy) == (1, 0)


def test_looking_skips_messages_already_seen(gateway, aws):
    for i in range(3):
        aws.send_message(QueueUrl=url(aws, "orders"), MessageBody=str(i))
    queue = gateway.queue("orders")
    first = {message.id for message in gateway.look(queue, set()).new}
    assert len(first) == 3
    assert gateway.look(queue, first).new == []


def test_looking_again_says_when_seen_messages_run_out_of_tries(gateway, aws):
    aws.send_message(QueueUrl=url(aws, "orders"), MessageBody="hi")
    queue = gateway.queue("orders")
    first = gateway.look(queue, set())
    seen = {message.id for message in first.new}
    assert first.last_try == 0
    assert gateway.look(queue, seen).last_try == 0
    assert gateway.look(queue, seen).last_try == 1  # the third of three tries


def test_send_many_fills_in_placeholders(gateway):
    queue = gateway.queue("orders")
    assert gateway.send(queue, '{"n": {index}}', copies=25, delay=0, group="") == 25
    bodies = {message.body for message in gateway.look(queue, set()).new}
    assert len(bodies) == 10
    assert all(isinstance(json.loads(body)["n"], int) for body in bodies)


def test_one_copy_is_sent_exactly_as_typed(gateway):
    queue = gateway.queue("orders")
    gateway.send(queue, "keep {index} as is", copies=1, delay=0, group="")
    assert gateway.look(queue, set()).new[0].body == "keep {index} as is"


def test_batches_respect_the_size_limit():
    big = "x" * 400_000
    assert [len(batch) for batch in module.batches([big] * 5)] == [2, 2, 1]
    assert [len(batch) for batch in module.batches(["a"] * 21)] == [10, 10, 1]


def test_fifo_round_trip(gateway):
    gateway.create(NewQueue("bills.fifo"))
    queue = gateway.queue("bills.fifo")
    assert queue.fifo
    # Two identical messages: neither may be dropped as a repeat.
    assert gateway.send(queue, "same", copies=2, delay=0, group="a") == 2
    assert gateway.queue("bills.fifo").waiting == 2


def test_create_with_failures_set_aside(gateway):
    gateway.create(NewQueue("jobs", max_receives=3))
    queue = gateway.queue("jobs")
    assert (queue.dlq_name, queue.max_receives) == ("jobs-failed", 3)
    assert gateway.queue("jobs-failed").retention == 1209600


def test_delete_message_empty_and_delete_queue(gateway):
    queue = gateway.queue("orders")
    gateway.send(queue, "a", copies=2, delay=0, group="")
    gateway.delete_message(queue, gateway.look(queue, set()).new[0].receipt)
    assert gateway.queue("orders").waiting == 1
    gateway.empty(queue)
    assert gateway.queue("orders").waiting == 0
    gateway.delete(queue)
    assert "orders" not in [found.name for found in gateway.queues()[0]]


def test_retry_asks_aws_to_return_messages_to_where_they_came_from(gateway):
    queue, dlq = gateway.queue("orders"), gateway.queue("orders-failed")
    gateway.sqs = MagicMock()
    gateway.retry(queue, dlq)
    gateway.sqs.start_message_move_task.assert_called_once_with(SourceArn=dlq.arn)


def test_links_find_functions_topics_and_buckets(gateway, aws):
    queue = gateway.queue("orders")
    sns = boto3.client("sns", region_name=REGION)
    topic = sns.create_topic(Name="order-events")["TopicArn"]
    sns.subscribe(TopicArn=topic, Protocol="sqs", Endpoint=queue.arn)
    events = boto3.client("events", region_name=REGION)
    events.put_rule(Name="nightly", ScheduleExpression="rate(1 day)")
    events.put_targets(Rule="nightly", Targets=[{"Id": "1", "Arn": queue.arn}])
    policy = {
        "Statement": [
            {"Effect": "Allow", "Condition": {"ArnLike": {"aws:SourceArn": "arn:aws:s3:::photo-uploads"}}},
        ]
    }
    aws.set_queue_attributes(QueueUrl=queue.url, Attributes={"Policy": json.dumps(policy)})
    found = gateway.links([gateway.queue("orders")])
    assert found.gaps == []
    assert found.data["orders"].senders == [
        Party("order-events", "SNS topic"),
        Party("nightly", "EventBridge rule"),
        Party("photo-uploads", "S3 bucket"),
    ]


def test_series_lines_up_measurements_with_minutes(gateway, monkeypatch):
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    page = {"MetricDataResults": [{"Id": "sent_0", "Timestamps": [now - timedelta(minutes=2)], "Values": [7.0]}]}
    client = MagicMock()
    client.get_paginator.return_value.paginate.return_value = [page]
    monkeypatch.setattr(gateway, "_client", lambda *_: client)
    series = gateway.series({"orders": ("sent",)}, hours=1, minutes=1).data["orders"]
    assert len(series.times) == 60
    assert series.sent[series.times.index(now - timedelta(minutes=2))] == 7.0
    queries = client.get_paginator.return_value.paginate.call_args.kwargs["MetricDataQueries"]
    assert len(queries) == 1  # AWS charges for each one


def test_a_missing_permission_is_a_gap_not_a_crash(gateway, monkeypatch):
    client = MagicMock()
    client.get_paginator.side_effect = denied()
    monkeypatch.setattr(gateway, "_client", lambda *_: client)
    # The paginator is made outside `explained`, so fail where botocore really does.
    client.get_paginator.side_effect = None
    client.get_paginator.return_value.paginate.side_effect = denied()
    found = gateway.series({"orders": ("sent",)}, hours=1, minutes=1)
    assert found.data == {}
    assert [(gap.action, gap.denied) for gap in found.gaps] == [("cloudwatch:GetMetricData", True)]


def trail_event(name, **record):
    base = {
        "eventTime": "2026-12-31T10:00:00Z",
        "eventName": name,
        "userIdentity": {"type": "IAMUser", "userName": "dana"},
    }
    return {"EventName": name, "CloudTrailEvent": json.dumps(base | record)}


def test_changes_are_read_from_account_history(gateway, monkeypatch):
    events = {
        "UpdateEventSourceMapping20150331": trail_event(
            "UpdateEventSourceMapping20150331",
            requestParameters={"functionName": "resize-worker", "scalingConfig": {"maximumConcurrency": 5}},
            responseElements={"eventSourceArn": "arn:aws:sqs:us-east-1:1:image-resize"},
        ),
        "DeleteQueue": trail_event("DeleteQueue", errorCode="AccessDenied", requestParameters={"queueUrl": "a/b"}),
    }
    client = MagicMock()
    client.lookup_events.side_effect = lambda LookupAttributes, **_: {
        "Events": [events[LookupAttributes[0]["AttributeValue"]]]
        if LookupAttributes[0]["AttributeValue"] in events
        else []
    }
    monkeypatch.setattr(gateway, "_client", lambda *_: client)
    [change] = gateway.changes().data
    assert (change.who, change.event, change.target) == ("dana", "UpdateEventSourceMapping", "resize-worker")
    assert change.queues == ("image-resize",)
    assert change.detail == "copies allowed at once: 5"


def test_message_log_is_read_when_the_account_keeps_one(gateway, monkeypatch):
    record = {
        "eventTime": "2026-12-31T10:00:00Z",
        "eventName": "SendMessage",
        "userIdentity": {"type": "AssumedRole", "arn": "arn:aws:sts::1:assumed-role/api/checkout-api"},
        "requestParameters": {"queueUrl": "https://sqs.us-east-1.amazonaws.com/1/orders"},
        "responseElements": {"messageId": "abc"},
    }
    client = MagicMock()
    client.describe_trails.return_value = {
        "trailList": [{"CloudWatchLogsLogGroupArn": "arn:aws:logs:us-east-1:1:log-group:trail:*"}]
    }
    client.get_paginator.return_value.paginate.return_value = [{"events": [{"message": json.dumps(record)}]}]
    monkeypatch.setattr(gateway, "_client", lambda *_: client)
    [transfer] = gateway.transfers().data
    assert (transfer.who, transfer.event, transfer.queue) == ("checkout-api", "SendMessage", "orders")
    assert client.get_paginator.return_value.paginate.call_args.kwargs["logGroupName"] == "trail"


@pytest.mark.parametrize(
    ("code", "words"),
    [
        ("InvalidClientTokenId", "doesn't recognise"),
        ("SignatureDoesNotMatch", "secret access key"),
        ("ExpiredToken", "expired"),
        ("AWS.SimpleQueueService.PurgeQueueInProgress", "60 seconds"),
        ("AccessDenied", "It needs sqs:ListQueues"),
    ],
)
def test_errors_say_what_to_do(code, words):
    error = ClientError({"Error": {"Code": code, "Message": "raw"}}, "ListQueues")
    assert words in translate(error, "sqs:ListQueues").message


def test_network_errors_are_explained():
    assert "internet connection" in translate(EndpointConnectionError(endpoint_url="x"), "sqs:ListQueues").message
