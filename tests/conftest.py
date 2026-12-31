import json

import boto3
import pytest
from django.core.cache import cache
from moto import mock_aws

from explorer import account as accounts
from explorer.aws.gateway import AwsGateway, Credentials

REGION = "us-east-1"
KEYS = {
    "access_key": "AKIAIOSFODNN7EXAMPLE",
    "secret_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "region": REGION,
}


@pytest.fixture(autouse=True)
def clean_memory():
    cache.clear()
    accounts._gateways.clear()


@pytest.fixture
def aws(monkeypatch):
    """A fake AWS with an `orders` queue that sets failures aside in `orders-failed`."""
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    with mock_aws():
        sqs = boto3.client("sqs", region_name=REGION, aws_access_key_id="x", aws_secret_access_key="x")
        failed = sqs.create_queue(QueueName="orders-failed")["QueueUrl"]
        arn = sqs.get_queue_attributes(QueueUrl=failed, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
        redrive = json.dumps({"deadLetterTargetArn": arn, "maxReceiveCount": 3})
        attributes = {"RedrivePolicy": redrive, "VisibilityTimeout": "120"}
        sqs.create_queue(QueueName="orders", Attributes=attributes)
        yield sqs


@pytest.fixture
def gateway(aws):
    return AwsGateway(Credentials(**KEYS))


@pytest.fixture
def demo(client):
    """A browser that has opened the sample account."""
    client.post("/connect/sample/")
    return client


@pytest.fixture
def connected(client, aws):
    """A browser connected to the fake AWS."""
    reply = client.post("/connect/", {**KEYS, "name": "Test"})
    assert reply.status_code == 200, reply.content
    return client
