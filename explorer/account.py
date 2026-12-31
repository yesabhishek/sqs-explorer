"""One connected account: the gateway to it, what we remember about it, and what we did."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from threading import Lock

from django.core.cache import cache

from . import insights
from .aws.demo import DemoGateway
from .aws.gateway import AwsGateway, Credentials
from .aws.regions import short_name
from .aws.types import Gap, Gateway, Links, Look, NewQueue, Partial, Party, Queue, Transfer

# How long each kind of answer stays fresh, in seconds.
QUEUES_FOR, CHANGES_FOR, LINKS_FOR, LOG_FOR = 5, 300, 600, 60 * 60 * 12
IDLE = 60 * 15  # forget keys held in memory after this long without use

_gateways: dict[str, tuple[AwsGateway, float]] = {}
_lock = Lock()


def _gateway(key: str, credentials: Credentials) -> AwsGateway:
    """Reuse a gateway between requests: building its clients is slow."""
    now = time.monotonic()
    with _lock:
        for old in [k for k, (_, used) in _gateways.items() if now - used > IDLE]:
            del _gateways[old]
        gateway = _gateways[key][0] if key in _gateways else AwsGateway(credentials)
        _gateways[key] = (gateway, now)
    return gateway


class Account:
    def __init__(self, connection: dict):
        self.id: str = connection["id"]
        self.name: str = connection["name"]
        self.region: str = connection["region"]
        self.demo: bool = connection.get("demo", False)
        self.gateway: Gateway
        if self.demo:
            self.key = f"demo-{self.id}"
            self.gateway = DemoGateway(self.id)
        else:
            credentials = Credentials(
                connection["access_key"], connection["secret_key"], self.region, connection.get("token", "")
            )
            packed = "\0".join((credentials.access_key, credentials.secret_key, credentials.region, credentials.token))
            self.key = hashlib.sha256(packed.encode()).hexdigest()
            self.gateway = _gateway(self.key, credentials)

    @property
    def region_name(self) -> str:
        return short_name(self.region)

    def forget(self):
        """Drop everything held in memory for this account."""
        with _lock:
            _gateways.pop(self.key, None)
        for name in ("queues", "pace", "links", "changes", "transfers", "day", "log"):
            cache.delete(f"{self.key}:{name}")

    # Remembering -----------------------------------------------------------------------


    # Reading ---------------------------------------------------------------------------


    # Changing --------------------------------------------------------------------------
