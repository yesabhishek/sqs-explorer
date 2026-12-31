"""Whole requests, against the sample account and against moto."""

import json
import re

import pytest
from django.contrib.staticfiles import finders
from django.test import Client

from .conftest import KEYS, TEMPORARY_KEY

LIVE = {"X-Live": "1"}


def text(reply):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", reply.content.decode()))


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
        ({"access_key": TEMPORARY_KEY}, "Add the session token"),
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


def test_sample_flow(demo):
    page = text(demo.get("/"))
    assert "image-resize is falling behind" in page
    assert "checkout-api" in page
    why = text(demo.get("/flow/image-resize/"))
    assert "dana changed resize-worker" in why


@pytest.mark.parametrize("path", ["/", "/queues/", "/queues/orders/", "/activity/"])
def test_live_part_is_a_fragment(demo, path):
    assert "<html" in demo.get(path).content.decode()
    assert "<html" not in demo.get(path, headers=LIVE).content.decode()


def test_sample_actions(demo):
    assert demo.post("/queues/orders/send/", {"body": "hi", "copies": 5}).json()["sent"] == 5
    assert demo.post("/queues/orders/retry/").json() == {"moved": 3}
    assert "Try them again" not in demo.get("/queues/orders/").content.decode()
    demo.post("/new-queue/", {"name": "mine", "order": "fifo", "visibility": 30, "retention": 86400, "set_aside": "on"})
    assert demo.get("/queues/mine.fifo/").status_code == 200
    log = text(demo.get("/activity/"))
    for words in ("You sent 5 messages to orders", "You retried 3 failed messages", "You created the queue mine.fifo"):
        assert words in log


def test_queue_names_that_cannot_exist_are_not_found(demo):
    assert demo.get("/queues/a%2Fb/").status_code == 404
    assert demo.get("/queues/gone/").status_code == 404
    assert "no longer exists" in text(demo.get("/queues/gone/"))


# A real account ------------------------------------------------------------------------


def test_opening_a_queue_never_reads_messages(connected, aws):
    """The old version received messages on every page view and pushed them into the DLQ."""
    url = aws.get_queue_url(QueueName="orders")["QueueUrl"]
    aws.send_message(QueueUrl=url, MessageBody="precious")
    for _ in range(6):
        connected.get("/queues/orders/")
        connected.get("/queues/orders/", headers=LIVE)
        connected.get("/", headers=LIVE)
    [message] = aws.receive_message(QueueUrl=url, AttributeNames=["All"])["Messages"]
    assert message["Attributes"]["ApproximateReceiveCount"] == "1"


def test_message_bodies_cannot_run_scripts(connected, aws):
    url = aws.get_queue_url(QueueName="orders")["QueueUrl"]
    attack = "\"'><script>alert(1)</script><img src=x onerror=alert(1)>"
    aws.send_message(QueueUrl=url, MessageBody=attack)
    aws.send_message(QueueUrl=url, MessageBody=json.dumps({attack: attack}))
    reply = connected.post("/queues/orders/look/")
    page = reply.content.decode()
    assert page.count("data-message=") == 2
    assert "<script" not in page
    assert "<img" not in page
    assert "script-src 'self'" in reply.headers["Content-Security-Policy"]


def test_send_then_look_then_delete(connected):
    reply = connected.post("/queues/orders/send/", {"body": '{"a": 1}\r\n', "copies": 1})
    assert reply.json() == {"sent": 1, "waiting": 1, "delayed": False}
    page = connected.post("/queues/orders/look/").content.decode()
    receipt = re.search(r'data-receipt="([^"]+)"', page)[1]
    assert connected.post("/queues/orders/delete-message/", {"receipt": receipt, "id": "1"}).json() == {"ok": True}
    assert "data-message" not in connected.post("/queues/orders/look/").content.decode()


@pytest.mark.parametrize(
    ("data", "words"),
    [
        ({"body": "  ", "copies": 1}, "Type something"),
        ({"body": "a", "copies": 0}, "1 to 10,000"),
        ({"body": "a", "copies": 10001}, "1 to 10,000"),
        ({"body": "a\x01", "copies": 1}, "hidden character"),
        ({"body": "a" * (1024 * 1024 + 1), "copies": 1}, "over 1 MB"),
    ],
)
def test_send_explains_mistakes(demo, data, words):
    reply = demo.post("/queues/orders/send/", data)
    assert reply.status_code == 400
    assert words in reply.json()["error"]


def test_risky_actions_need_the_name_typed(connected):
    for path in ("empty", "delete"):
        assert connected.post(f"/queues/orders/{path}/", {"confirm": "order"}).status_code == 400
        assert connected.post(f"/queues/orders/{path}/", {"confirm": "orders"}).json() == {"ok": True}
    assert connected.get("/queues/orders/").status_code == 404


@pytest.mark.parametrize("name", ["", "has space", "x" * 69, "héllo", "a/b"])
def test_bad_queue_names_are_refused(demo, name):
    data = {"name": name, "order": "standard", "visibility": 30, "retention": 86400}
    assert demo.post("/new-queue/", data).status_code == 400


def test_missing_permissions_show_as_a_note(connected, monkeypatch):
    from explorer.aws.gateway import AwsGateway
    from explorer.aws.types import Gap, Partial

    gap = Gap("cloudwatch:GetMetricData", "no", denied=True)
    monkeypatch.setattr(AwsGateway, "series", lambda *_, **__: Partial({}, [gap]))
    page = text(connected.get("/", headers=LIVE))
    assert "Some of the picture is missing" in page
    assert "cloudwatch:GetMetricData" in page


# Plumbing ------------------------------------------------------------------------------


def test_static_files_are_served_without_debug(client, settings):
    assert not settings.DEBUG
    for name in ("css/app.css", "js/app.js", "js/motion.js", "vendor/motion.js", "img/aws.svg"):
        assert finders.find(f"explorer/{name}")
        assert client.get(f"/static/explorer/{name}").status_code == 200


def test_templates_have_no_inline_code(demo):
    """The content security policy would silently block it."""
    for path in ("/", "/queues/", "/queues/orders/", "/activity/", "/connect/", "/flow/orders/"):
        page = demo.get(path).content.decode()
        assert not re.search(r"\s(style|on[a-z]+)=", page), path


def test_health(client):
    assert client.get("/healthz/").content == b"ok"
