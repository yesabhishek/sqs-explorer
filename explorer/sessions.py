"""Sessions kept entirely in an encrypted cookie.

Django's own signed_cookies backend signs the data but does not encrypt it, so anyone who
can read the cookie can read the AWS keys inside. This one encrypts it.
"""

import base64
import hashlib
import json
import zlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore as SignedCookies

# Browsers drop cookies over 4096 bytes, name and attributes included.
MAX_COOKIE = 3900


class SessionTooLarge(Exception):
    """The session no longer fits in one cookie."""


def _fernet() -> Fernet:
    digest = hashlib.sha256(b"sqs-explorer.session." + settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


class SessionStore(SignedCookies):
    def load(self):
        try:
            data = _fernet().decrypt(self.session_key.encode(), ttl=settings.SESSION_COOKIE_AGE)
            return json.loads(zlib.decompress(data))
        except (InvalidToken, ValueError, zlib.error, AttributeError):
            self.create()
            return {}

    def _get_session_key(self):
        packed = zlib.compress(json.dumps(self._session, separators=(",", ":")).encode(), 9)
        return _fernet().encrypt(packed).decode()

    def check_size(self):
        """Raise before a response would carry a cookie the browser throws away."""
        if len(self._get_session_key()) > MAX_COOKIE:
            raise SessionTooLarge
