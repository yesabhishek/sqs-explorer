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
