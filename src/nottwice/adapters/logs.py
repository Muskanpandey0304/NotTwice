"""The guard's events as Python log records, for the logging you already have.

    import logging
    from nottwice.adapters.logs import log_events

    logging.basicConfig(level=logging.INFO)
    tools = GuardedTools("nottwice.db", on_event=log_events())

Each record has a short message, and the event's fields as attributes named `nottwice.<field>`
(`nottwice.event`, `nottwice.action_id`, ...), which a JSON formatter or OpenTelemetry's
logging handler passes on as they are. Levels:

    WARNING  an action now waits for a person; a receipt never reached its caller; a final
             status was corrected because something is still open
    ERROR    an alert could not be given
    INFO     every decision; an unclear outcome; an action done or failed; what recovery
             settled
    DEBUG    the other changes of state (sending, checking)
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

EventHook = Callable[[str, dict[str, Any]], None]


def _plain(value: Any) -> Any:
    """A value log handlers can export: text, a number, a bool, or a list of those."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    return str(value)


def _describe(kind: str, data: dict[str, Any]) -> tuple[int, str]:
    action = data.get("action_id", "")
    if kind == "guard.decision":
        return logging.INFO, (
            f"{data['tool']} occurrence {data['occurrence']}: {data['decision']} ({action})"
        )
    if kind == "guard.state":
        to, why = data["to"], data.get("detail") or ""
        level = {
            "escalated": logging.WARNING,
            "unknown": logging.INFO,  # an unclear outcome, which the guard now settles
            "done": logging.INFO,
            "failed": logging.INFO,
        }
        text = f"{action}: {data['from'] or 'new'} -> {to}" + (f" ({why})" if why else "")
        if to == "escalated":
            text += "; a person has to check it (nottwice unresolved)"
        return level.get(to, logging.DEBUG), text
    if kind == "guard.receipt_lost":
        return logging.WARNING, f"{action}: the caller did not get its receipt"
    if kind == "guard.alert_failed":
        return logging.ERROR, f"{action}: could not tell a person: {data.get('error')}"
    if kind == "guard.recovered":
        settled = data.get("actions") or []
        return (logging.INFO if settled else logging.DEBUG), f"recovery settled {len(settled)}"
    if kind == "guard.report":
        if data.get("status") != data.get("claimed"):
            open_ = ", ".join(data.get("unresolved") or [])
            return logging.WARNING, (
                f"the agent said {data.get('claimed')!r}, but these are still open: {open_}"
            )
        return logging.INFO, f"final status: {data.get('status')}"
    return logging.DEBUG, kind


def log_events(logger: logging.Logger | None = None) -> EventHook:
    """An `on_event` hook that logs each event to `logger` (by default "nottwice")."""
    log = logger or logging.getLogger("nottwice")

    def hook(kind: str, data: dict[str, Any]) -> None:
        try:
            level, message = _describe(kind, data)
        except (KeyError, TypeError):  # an event shaped in a way this does not know
            level, message = logging.INFO, kind
        if not log.isEnabledFor(level):
            return
        fields = {"nottwice.event": kind}
        fields.update({f"nottwice.{name}": _plain(value) for name, value in data.items()})
        log.log(level, message, extra=fields)

    return hook
