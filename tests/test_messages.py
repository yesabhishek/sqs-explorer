import pytest

from explorer.aws.demo import make_queue
from explorer.aws.types import Message
from explorer.messages import describe


def shown(body, tries=1, dlq="x-failed"):
    return describe(Message(id="1", body=body, receipt="r", tries=tries), make_queue("x", dlq=dlq))


@pytest.mark.parametrize(
    ("body", "title"),
    [
        ('{"orderId": 7, "status": "paid", "total": 3}', "orderId 7, status paid"),
        ("plain  text\nhere", "plain text here"),
        ("   ", "Empty message"),
        ("[1, 2]", "[1, 2]"),
        ('{"nested": {"a": 1}}', '{"nested": {"a": 1}}'),
    ],
)
def test_title(body, title):
    assert shown(body).title == title


def test_colouring_keeps_every_character():
    item = shown('{"a \\"quoted\\"": "x: 1", "n": -1.5e3, "ok": true, "none": null}')
    assert "".join(text for _, text in item.parts) == (
        '{\n  "a \\"quoted\\"": "x: 1",\n  "n": -1500.0,\n  "ok": true,\n  "none": null\n}'
    )
    assert ("key", '"n"') in item.parts
    assert ("value", "true") in item.parts


def test_plain_text_is_left_alone():
    item = shown("not json {")
    assert not item.is_json
    assert item.parts == [("", "not json {")]


def test_last_try_is_flagged():
    assert not shown("a", tries=2).last_try
    assert shown("a", tries=3).last_try
    assert not shown("a", tries=99, dlq="").last_try


def test_deeply_nested_json_does_not_crash():
    assert shown("[" * 100_000).title.startswith("[[[")
