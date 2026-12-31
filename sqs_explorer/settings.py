"""Settings for SQS Explorer.

There is no database. AWS keys live in an encrypted cookie in the user's browser, and
short-lived AWS results are cached in memory.
"""

import os
import secrets
from pathlib import Path

from django.utils.csp import CSP
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, "").split(",") if item.strip()]


def load_secret_key() -> str:
    """Use DJANGO_SECRET_KEY, or keep a generated one next to the code."""
    if key := os.environ.get("DJANGO_SECRET_KEY"):
        return key
    path = BASE_DIR / ".secret_key"
    try:
        # O_EXCL so two processes starting together cannot each write a key.
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
            handle.write(secrets.token_urlsafe(50))
    except FileExistsError:
        pass
    except OSError:
        # Read-only disk: sessions end when the app restarts.
        return secrets.token_urlsafe(50)
    return path.read_text().strip() or secrets.token_urlsafe(50)


SECRET_KEY = load_secret_key()
DEBUG = env_bool("DEBUG")
HTTPS = env_bool("HTTPS")

ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]", *env_list("ALLOWED_HOSTS")]
CSRF_TRUSTED_ORIGINS = [
    # ".example.com" allows every subdomain, which CSRF spells "*.example.com".
    f"https://{'*' if host.startswith('.') else ''}{host}"
    for host in env_list("ALLOWED_HOSTS")
    if HTTPS and host != "*"
]

INSTALLED_APPS = [
    "whitenoise.runserver_nostatic",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "explorer",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "sqs_explorer.urls"
WSGI_APPLICATION = "sqs_explorer.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "explorer.context.navigation",
            ],
        },
    },
]

DATABASES = {}

# Sessions: encrypted, in the browser only, gone when the browser closes.
SESSION_ENGINE = "explorer.sessions"
SESSION_COOKIE_NAME = "sqs_explorer"
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_AGE = 60 * 60 * 12
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_SECURE = HTTPS

if HTTPS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Everything is served from here, so nothing else may load. Message bodies are written by
# other systems, and this is the second line of defence after template escaping.
SECURE_CSP = {
    "default-src": [CSP.NONE],
    "script-src": [CSP.SELF],
    "style-src": [CSP.SELF],
    "img-src": [CSP.SELF],
    "font-src": [CSP.SELF],
    "connect-src": [CSP.SELF],
    "form-action": [CSP.SELF],
    "base-uri": [CSP.NONE],
    "frame-ancestors": [CSP.NONE],
}
SECURE_REFERRER_POLICY = "same-origin"

# In memory, so run one process with several threads (see the Dockerfile).
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "OPTIONS": {"MAX_ENTRIES": 5000},
    }
}

# Each queue costs a few AWS requests per refresh, so there is a limit.
MAX_QUEUES = int(os.environ.get("MAX_QUEUES", "300"))

STATIC_URL = "/static/"
# Served straight from the source folder, so there is no collectstatic step to forget.
WHITENOISE_USE_FINDERS = True

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"explorer": {"handlers": ["console"], "level": "INFO"}},
}
