"""Pages, the live parts inside them, and the actions people take.

A page that waits on AWS is sent straight away with a placeholder. The browser then asks for
the same address with an `X-Live` header, gets just the live part back, and repeats that to
stay up to date.
"""

from __future__ import annotations

import logging
from functools import wraps

from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.vary import vary_on_headers

from . import connections, insights
from .aws import permissions
from .aws.regions import regions
from .aws.types import AwsError
from .forms import DELAYS, ConnectForm, NewQueueForm, SendForm, first_error
from .messages import describe
from .sessions import SessionTooLarge

log = logging.getLogger(__name__)


def is_live(request) -> bool:
    return "X-Live" in request.headers


def needs_account(view):
    """Give the view `request.account`, or send the visitor to connect one."""

    @wraps(view)
    @never_cache
    def wrapped(request, *args, **kwargs):
        request.account = connections.current(request)
        if request.account is None:
            if is_live(request) or request.method == "POST":
                return JsonResponse({"error": "Your session ended. Connect again to carry on."}, status=401)
            return redirect("connect")
        return view(request, *args, **kwargs)

    return wrapped


def live_page(request, page: str, part: str, ready: bool, build, context: dict | None = None) -> HttpResponse:
    """Render a whole page, or only its live part. `build` returns the live part's context."""
    context = context or {}
    if not is_live(request) and not ready:
        return render(request, page, context)
    try:
        context |= build()
    except AwsError as error:
        context |= {"error": error}
        part = "explorer/partials/error.html"
    return render(request, part if is_live(request) else page, {**context, "live": part})


def action(view):
    """A POST that changes something. Answers in JSON, errors included."""

    @wraps(view)
    @require_POST
    @needs_account
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except AwsError as error:
            return JsonResponse({"error": error.message}, status=400)

    return wrapped


def refuse(message: str) -> JsonResponse:
    return JsonResponse({"error": message}, status=400)


# Flow ----------------------------------------------------------------------------------


@require_GET
@vary_on_headers("X-Live")
@needs_account
def flow(request):
    account = request.account
    return live_page(
        request,
        "explorer/flow.html",
        "explorer/partials/flow.html",
        account.ready("queues", "pace", "links", "transfers"),
        lambda: {"flow": account.flow()},
        {"section": "flow"},
    )


@require_GET
@needs_account
def lane(request, name):
    try:
        found = request.account.lane(name)
    except AwsError as error:
        return render(request, "explorer/partials/error.html", {"error": error})
    if found is None:
        return render(request, "explorer/partials/error.html", {"error": AwsError("That queue no longer exists.")})
    row, explanation, chart = found
    return render(request, "explorer/partials/lane.html", {"lane": row, "why": explanation, "chart": chart})


# Queues --------------------------------------------------------------------------------


# Activity ------------------------------------------------------------------------------


# Connecting ----------------------------------------------------------------------------
