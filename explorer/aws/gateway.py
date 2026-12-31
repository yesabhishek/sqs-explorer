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


@dataclass(frozen=True)
class Credentials:
    access_key: str
    secret_key: str
    region: str
    token: str = ""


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


    # Messages --------------------------------------------------------------------------


    # Queues ----------------------------------------------------------------------------
