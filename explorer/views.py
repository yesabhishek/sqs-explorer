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


@require_GET
@vary_on_headers("X-Live")
@needs_account
def queues(request):
    account = request.account

    def build():
        found = account.queues()
        failed, aside = insights.failed_counts(found), insights.dead_letter_names(found)
        sources: dict[str, list[str]] = {}
        for queue in found:
            if queue.dlq_name:
                sources.setdefault(queue.dlq_name, []).append(queue.name)
        rows = [
            {
                "queue": queue,
                "failed": failed.get(queue.name, 0),
                "holds_for": insights.join(sources[queue.name]) if queue.name in aside else "",
            }
            for queue in sorted(found, key=lambda queue: (queue.name in aside, -queue.waiting, queue.name))
        ]
        return {
            "rows": rows,
            "waiting": sum(row["queue"].waiting for row in rows if not row["holds_for"]),
            "with_failures": sum(1 for row in rows if row["failed"]),
            "total": account.total(),
        }

    return live_page(
        request,
        "explorer/queues.html",
        "explorer/partials/queues.html",
        account.ready("queues"),
        build,
        {"form": NewQueueForm(), "section": "queues"},
    )


@action
def new_queue(request):
    form = NewQueueForm(request.POST)
    if not form.is_valid():
        return refuse(first_error(form))
    return JsonResponse({"name": request.account.create(form.new_queue())})


@require_GET
@vary_on_headers("X-Live")
@needs_account
def queue(request, name):
    account = request.account
    try:
        found = account.queue(name)
        dlq = account.queue(found.dlq_name) if found.dlq_name else None
        sources = [other.name for other in account.sources(found)]
    except AwsError as error:
        part = "explorer/partials/error.html" if is_live(request) else "explorer/missing.html"
        return render(request, part, {"error": error, "name": name}, status=200 if is_live(request) else 404)
    context = {
        "queue": found,
        "dlq": dlq,
        "sources": sources,
        "holds_for": insights.join(sources) if sources else "",
        "delays": DELAYS,
        "section": "queues",
    }
    return render(request, "explorer/partials/queue.html" if is_live(request) else "explorer/queue.html", context)


@action
def look(request, name):
    account = request.account
    found = account.queue(name)
    seen = set(request.POST.getlist("seen"))
    result = account.look(found, seen)
    context = {
        "messages": [describe(message, found) for message in result.new],
        "queue": found,
        "last_try": result.last_try,
    }
    return render(request, "explorer/partials/messages.html", context)


@action
def send(request, name):
    form = SendForm(request.POST)
    if not form.is_valid():
        return refuse(first_error(form))
    account, data = request.account, form.cleaned_data
    found = account.queue(name)
    sent = account.send(found, data["body"], copies=data["copies"], delay=data["delay"] or 0, group=data["group"])
    if sent < data["copies"]:
        return refuse(f"AWS took {sent:,} of {data['copies']:,} messages. Send the rest again.")
    waiting = account.queue(name).waiting
    return JsonResponse({"sent": sent, "waiting": waiting, "delayed": bool(data["delay"])})


@action
def retry(request, name):
    account = request.account
    found = account.queue(name)
    if not found.dlq_name:
        return refuse("This queue doesn’t set failed messages aside, so there is nothing to retry.")
    moved = account.retry(found)
    return JsonResponse({"moved": moved})


@action
def delete_message(request, name):
    receipt = request.POST.get("receipt", "")
    if not receipt:
        return refuse("Look at the messages again, then delete.")
    account = request.account
    account.delete_message(account.queue(name), receipt, request.POST.get("id", "")[:100])
    return JsonResponse({"ok": True})


def confirmed(request, name: str) -> bool:
    return request.POST.get("confirm", "").strip() == name


@action
def empty_queue(request, name):
    if not confirmed(request, name):
        return refuse(f"Type {name} to confirm.")
    account = request.account
    account.empty(account.queue(name))
    return JsonResponse({"ok": True})


@action
def delete_queue(request, name):
    if not confirmed(request, name):
        return refuse(f"Type {name} to confirm.")
    account = request.account
    account.delete(account.queue(name))
    return JsonResponse({"ok": True})


# Activity ------------------------------------------------------------------------------


@require_GET
@vary_on_headers("X-Live")
@needs_account
def activity(request):
    account = request.account
    return live_page(
        request,
        "explorer/activity.html",
        "explorer/partials/activity.html",
        account.ready("queues", "day", "changes", "links", "transfers"),
        lambda: {"activity": account.activity()},
        {"query": request.GET.get("q", "")[:100], "section": "activity"},
    )


# Connecting ----------------------------------------------------------------------------


@never_cache
def connect(request):
    if request.method != "POST":
        context = {
            "connections": connections.all_connections(request),
            "current": request.session.get(connections.CURRENT),
            "regions": regions().items(),
            "policies": [
                ("Just look around", "See queues, speed and history, and read messages", permissions.LOOK_AROUND),
                ("Do everything", "Also send, retry, delete and create", permissions.DO_EVERYTHING),
            ],
        }
        return render(request, "explorer/connect.html", context)

    form = ConnectForm(request.POST)
    if not form.is_valid():
        return refuse(first_error(form))
    before = dict(request.session.items())
    try:
        account = connections.add(request, form.connection())
        account.gateway.check()
        return JsonResponse({"queues": account.total()})
    except AwsError as error:
        message = error.message
    except SessionTooLarge:
        message = "There’s no room for another account. Remove one below first."
    # Only keep connections that work.
    request.session.clear()
    request.session.update(before)
    return refuse(message)


@require_POST
def connect_sample(request):
    try:
        account = connections.add(request, {"demo": True, "name": "Sample queues", "region": "us-east-1"})
    except SessionTooLarge:
        return redirect("connect")
    account.gateway.check()
    return redirect("flow")


@require_POST
def use_connection(request):
    connections.use(request, request.POST.get("id", ""))
    return redirect("flow")


@require_POST
def remove_connection(request):
    connections.remove(request, request.POST.get("id", ""))
    return redirect("connect")


@require_GET
def health(request):
    return HttpResponse("ok", content_type="text/plain")
