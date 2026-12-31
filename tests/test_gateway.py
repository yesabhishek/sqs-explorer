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
