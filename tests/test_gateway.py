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
