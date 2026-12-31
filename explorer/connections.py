"""The accounts someone has connected, kept in their encrypted session cookie."""

from __future__ import annotations

import secrets

from .account import Account

LIST, CURRENT = "connections", "current"


def all_connections(request) -> list[dict]:
    return request.session.get(LIST, [])


def current(request) -> Account | None:
    chosen = request.session.get(CURRENT)
    connection = next((item for item in all_connections(request) if item["id"] == chosen), None)
    return Account(connection) if connection else None


def _store(request, connections: list[dict], chosen: str | None):
    request.session[LIST] = connections
    request.session[CURRENT] = chosen
    request.session.check_size()


def add(request, connection: dict) -> Account:
    """Save a connection and switch to it. Connecting the same thing again replaces it."""
    connection = {**connection, "id": secrets.token_hex(6)}
    same = ("demo", "access_key", "region")
    others = [item for item in all_connections(request) if any(item.get(key) != connection.get(key) for key in same)]
    _store(request, [*others, connection], connection["id"])
    return Account(connection)


def use(request, connection_id: str) -> bool:
    if any(item["id"] == connection_id for item in all_connections(request)):
        request.session[CURRENT] = connection_id
        return True
    return False


def remove(request, connection_id: str):
    kept = []
    for item in all_connections(request):
        if item["id"] == connection_id:
            Account(item).forget()
        else:
            kept.append(item)
    chosen = request.session.get(CURRENT)
    if chosen == connection_id:
        chosen = kept[0]["id"] if kept else None
    _store(request, kept, chosen)
