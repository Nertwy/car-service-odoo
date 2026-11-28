from typing import Any, NamedTuple

import requests

from ..exceptions import ReminderError

REQUEST_TIMEOUT = 10


class ApiResult(NamedTuple):
    """Outcome of one call to an external messaging API."""

    ok: bool
    error: str


def post_json(url: str, **kwargs: Any) -> requests.Response:
    """POST to an external API without leaking the URL on failure.

    Telegram keeps the bot token inside the URL, and ``requests`` repeats the URL in
    its error text. Any network error is replaced by a message with only the error
    class, and the original exception is dropped from the traceback too.

    Args:
        url: endpoint to call
        kwargs: extra arguments for ``requests.post``

    Returns:
        the HTTP response

    Raises:
        ReminderError: the request could not be completed
    """
    try:
        return requests.post(url, timeout=REQUEST_TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        raise ReminderError(type(exc).__name__) from None
