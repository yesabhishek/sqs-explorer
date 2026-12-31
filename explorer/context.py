from . import connections


def navigation(request) -> dict:
    """What the page header needs."""
    account = getattr(request, "account", None) or connections.current(request)
    return {"account": account}
