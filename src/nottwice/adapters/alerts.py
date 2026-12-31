"""Telling a person when an action waits for them.

    tools = GuardedTools("nottwice.db", on_needs_human=webhook("https://hooks.example/T0/B0"))

`webhook` posts each Alert as JSON, with a `text` field that chat tools such as Slack show as
the message. It sends from a thread of its own, so the guard does not wait for the network,
and a failure is logged, never raised: the action stays in the journal either way, for
`nottwice unresolved`.
"""

from __future__ import annotations

import json
import logging
import string
import threading
import urllib.request
from collections.abc import Callable, Mapping

from nottwice.core import Alert

log = logging.getLogger("nottwice.alerts")


def webhook(
    url: str, headers: Mapping[str, str] | None = None, timeout: float = 10.0
) -> Callable[[Alert], None]:
    """A hook for `on_needs_human` that posts each alert to `url`."""
    if not url.startswith(("https://", "http://")):
        raise ValueError(f"a webhook URL starts with https:// or http://, not {url[:12]!r}")
    sent = {"Content-Type": "application/json", **(headers or {})}

    def post(alert: Alert) -> None:
        body = json.dumps(alert.to_dict()).encode()
        request = urllib.request.Request(url, data=body, headers=sent, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:
                reply.read()
        except Exception as error:
            # Not the URL itself: a chat webhook's URL is its secret.
            log.warning("could not send the alert for %s: %s", alert.action_id, error)

    def notify(alert: Alert) -> None:
        # Not a daemon thread: an alert raised just before the program ends still goes out.
        threading.Thread(target=post, args=(alert,), name="nottwice-alert").start()

    return notify


def from_environment(text: str, environ: Mapping[str, str]) -> str:
    """`text` with each `${NAME}` read from the environment, so that a secret webhook URL
    can stay out of the command line and out of an MCP client's settings file."""
    try:
        return string.Template(text).substitute(environ)
    except KeyError as missing:
        raise ValueError(f"no environment variable {missing}") from None
    except ValueError:
        raise ValueError("write a literal $ as $$") from None
