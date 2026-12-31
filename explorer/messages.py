"""Gets a message ready to show: a title, coloured JSON, and how close it is to failing."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .aws.types import Message, Queue

# One token of formatted JSON at a time: a key, a string, or a bare value.
TOKEN = re.compile(
    r'(?P<key>"(?:[^"\\]|\\.)*"(?=:))|(?P<text>"(?:[^"\\]|\\.)*")|(?P<value>-?\d[\d.eE+-]*|true|false|null)'
)
BIG = 100_000  # colouring a huge message makes the page crawl


@dataclass
class Shown:
    message: Message
    title: str
    parts: list[tuple[str, str]]  # (kind, text), where kind is a CSS class or empty
    is_json: bool
    tries: str
    last_try: bool


def parse(body: str):
    """The JSON value if the body is an object or a list, otherwise None."""
    try:
        value = json.loads(body)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, (dict, list)) else None


def title(body: str, value) -> str:
    if isinstance(value, dict):
        simple = [f"{key} {item}" for key, item in value.items() if isinstance(item, (str, int, float)) and item != ""]
        if simple:
            return shorten(", ".join(simple[:2]))
    return shorten(" ".join(body.split())) or "Empty message"


def shorten(text: str, size: int = 70) -> str:
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


def colour(text: str) -> list[tuple[str, str]]:
    parts, end = [], 0
    for match in TOKEN.finditer(text):
        if match.start() > end:
            parts.append(("", text[end : match.start()]))
        parts.append((match.lastgroup or "", match[0]))
        end = match.end()
    parts.append(("", text[end:]))
    return parts


def describe(message: Message, queue: Queue) -> Shown:
    value = parse(message.body)
    if value is None:
        parts = [("", message.body)]
    else:
        text = json.dumps(value, indent=2, ensure_ascii=False)
        parts = colour(text) if len(text) < BIG else [("", text)]
    limit = queue.max_receives
    return Shown(
        message=message,
        title=title(message.body, value),
        parts=parts,
        is_json=value is not None,
        tries=f"try {message.tries} of {limit}"
        if limit
        else f"picked up {message.tries} times".replace(" 1 times", " once"),
        last_try=bool(limit and message.tries >= limit),
    )
