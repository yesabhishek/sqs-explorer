"""Keys must not be readable from the cookie, on disk or on the page."""

import pytest
from django.test import override_settings

from explorer.sessions import SessionStore, SessionTooLarge

from .conftest import KEYS


def store(**data):
    session = SessionStore()
    session.update(data)
    session.save()
    return session.session_key


def test_round_trip():
    assert SessionStore(store(a=1))["a"] == 1


def test_a_changed_cookie_is_ignored():
    key = store(a=1)
    assert dict(SessionStore(key[:-4] + "AAAA").items()) == {}
    assert dict(SessionStore("nonsense").items()) == {}


def test_a_cookie_from_another_key_is_ignored():
    key = store(a=1)
    with override_settings(SECRET_KEY="something else"):
        assert dict(SessionStore(key).items()) == {}


def test_too_much_data_is_refused_before_the_browser_drops_it():
    import secrets

    session = SessionStore()
    session["blob"] = secrets.token_hex(4000)
    with pytest.raises(SessionTooLarge):
        session.check_size()


def test_keys_are_encrypted_and_never_shown(connected):
    from django.core import signing

    cookie = connected.cookies["sqs_explorer"]
    assert KEYS["secret_key"] not in cookie.value
    with pytest.raises(signing.BadSignature):
        signing.loads(cookie.value, salt="django.contrib.sessions.backends.signed_cookies")
    assert cookie["httponly"]
    assert not cookie["max-age"]  # gone when the browser closes
    for page in ("/connect/", "/queues/orders/"):
        assert KEYS["secret_key"] not in connected.get(page).content.decode()
