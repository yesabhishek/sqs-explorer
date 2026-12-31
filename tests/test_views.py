"""Whole requests, against the sample account and against moto."""

import json
import re

import pytest
from django.contrib.staticfiles import finders
from django.test import Client

from .conftest import KEYS

LIVE = {"X-Live": "1"}


# Getting in ----------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/queues/", "/queues/orders/", "/activity/"])
def test_pages_send_newcomers_to_connect(client, path):
    assert client.get(path).headers["Location"] == "/connect/"
    assert client.get(path, headers=LIVE).status_code == 401


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"access_key": ""}, "Add your access key ID"),
        ({"access_key": "hello"}, "should start with AKIA or ASIA"),
        ({"secret_key": ""}, "Add your secret access key"),
        ({"access_key": "ASIAIOSFODNN7EXAMPLE"}, "Add the session token"),
        ({"region": "mars-1"}, "Pick a region"),
    ],
)
def test_connect_explains_mistakes(client, change, words):
    reply = client.post("/connect/", {**KEYS, **change})
    assert reply.status_code == 400
    assert words in reply.json()["error"]


def test_connect_counts_queues(connected):
    assert connected.post("/connect/", KEYS).json() == {"queues": 2}
    # Connecting the same key again replaces it.
    assert len(connected.session["connections"]) == 1


def test_a_connection_that_fails_is_not_kept(client, aws, monkeypatch):
    from explorer.aws.gateway import AwsGateway
    from explorer.aws.types import AwsError

    def fail(self):
        raise AwsError("Nope")

    monkeypatch.setattr(AwsGateway, "check", fail)
    reply = client.post("/connect/", KEYS)
    assert reply.json() == {"error": "Nope"}
    assert not client.session.get("connections")


def test_switch_and_forget_accounts(connected):
    real = connected.session["current"]
    connected.post("/connect/sample/")
    assert connected.session["current"] != real
    connected.post("/connect/use/", {"id": real})
    assert connected.session["current"] == real
    connected.post("/connect/remove/", {"id": real})
    assert [item["name"] for item in connected.session["connections"]] == ["Sample queues"]


def test_changes_need_a_csrf_token():
    strict = Client(enforce_csrf_checks=True)
    assert strict.post("/connect/sample/").status_code == 403


# The sample account --------------------------------------------------------------------


# A real account ------------------------------------------------------------------------


# Plumbing ------------------------------------------------------------------------------
