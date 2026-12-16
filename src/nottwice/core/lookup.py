"""Reading a lookup reply: is the action in it, surely not in it, or can the reply not tell?

Services answer in their own ways, so the contract says where things are (`items_field`,
`item_fields`, `time_field`, `as_of_field`; a dot goes one level down). Times may be seconds
or milliseconds since 1970, a datetime, or ISO 8601 text, the last two with a time zone.

Only a reply that was understood may say that something is not there: taking one that was
not for "not found" could send the request a second time.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from .contracts import Lookup
from .identity import canonical_value
from .journal import Action

MISSING = object()  # no value at that place, which is not the same as a null
# Seconds (10 digits) or milliseconds (13) since 1970; other runs of digits are not times.
_DIGITS = re.compile(r"\d{10}(\.\d+)?|\d{13}")
_MILLISECONDS_FROM = 1e11  # as seconds this would be the year 5138
_UNKNOWN_UNIT_FROM = 1e14  # microseconds or finer


@dataclass(frozen=True)
class Answer:
    """What one lookup established. "unsure": the reply cannot tell either way."""

    verdict: Literal["found", "absent", "unsure", "stale", "error"]
    item: Mapping[str, Any] = field(default_factory=dict)
    why: str = ""


def at(data: Any, path: str) -> Any:
    """The value at a name, or at a dotted path through objects; MISSING if there is none."""
    if isinstance(data, Mapping) and path in data:
        return data[path]
    for key in path.split("."):
        if not isinstance(data, Mapping) or key not in data:
            return MISSING
        data = data[key]
    return data


@dataclass(frozen=True)
class Moment:
    seconds: float  # since 1970
    cut: float  # how much later than this the real time may be, if it was cut short


def moment(value: Any) -> Moment | None:
    """A time from a reply, or None if it cannot be read for certain."""
    if isinstance(value, datetime):
        return Moment(value.timestamp(), 0.0) if value.tzinfo else None
    if isinstance(value, str):
        value = value.strip()
        if _DIGITS.fullmatch(value):
            value = float(value) if "." in value else int(value)
        else:
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError:
                return None
            if parsed.tzinfo is None:  # in which zone?
                return None
            return Moment(parsed.timestamp(), 0.001 if parsed.microsecond else 1.0)
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    if value >= _UNKNOWN_UNIT_FROM:
        return None
    unit = 0.001 if value >= _MILLISECONDS_FROM else 1.0
    return Moment(value * unit, unit if isinstance(value, int) else 0.0)


def read_reply(action: Action, contract: Lookup, payload: Mapping[str, Any]) -> Answer:
    """Look for the action in a lookup's reply."""
    items = at(payload, contract.items_field)
    if items is MISSING and set(payload) == {"result"}:
        items = payload["result"]  # the tool answered with a bare list
    if not isinstance(items, list):
        return Answer("unsure", why=f"the reply has no list at '{contract.items_field}'")

    since = (action.first_sent_at or 0.0) - contract.clock_skew_seconds
    ref_path = None
    if contract.ref_param:
        ref_path = contract.item_fields.get(contract.ref_param, contract.ref_param)
    doubt = ""  # why "not found" would prove nothing
    for item in items:
        if not isinstance(item, Mapping):
            doubt = "an item is not an object"
            continue
        if ref_path:
            reference = at(item, ref_path)
            if reference == action.action_id:
                return Answer("found", item)
            if reference is not MISSING:
                continue  # it carries another reference, or none: it is not ours
        likeness, unclear = _likeness(item, action.args, contract)
        if likeness == "other":
            continue
        written = moment(at(item, contract.time_field))
        if written is None:
            doubt = f"an item's '{contract.time_field}' is not a time that can be read"
            continue
        if written.cut:
            if written.seconds + written.cut <= since:
                continue  # from before the request was sent
        elif written.seconds < since:
            continue
        if ref_path:
            # A matching item with no reference field at all means the service does not
            # return references, so not finding ours would prove nothing.
            doubt = "the items carry no reference"
        elif likeness == "same":
            return Answer("found", item)
        elif likeness == "similar":
            doubt = "an item matches only if capitals or number formats are ignored"
        else:
            doubt = unclear
    return Answer("unsure", why=doubt) if doubt else Answer("absent")


def _likeness(
    item: Mapping[str, Any], args: Mapping[str, Any], contract: Lookup
) -> tuple[Literal["same", "similar", "partial", "other"], str]:
    """How an item compares with what was asked for. A service may hand a number back as
    text, so that still counts as the same. "similar": alike only if capitals and number
    formats are ignored. "partial": something needed to tell is missing, named in the text."""
    similar, unclear = False, ""
    for name in contract.identify:
        theirs = at(item, contract.item_fields.get(name, name))
        ours = args.get(name)
        if theirs is MISSING:
            # A service asked for items with this value need not repeat it in each one.
            if name not in contract.lookup_args:
                unclear = f"an item has no '{contract.item_fields.get(name, name)}'"
            continue
        if ours is None and theirs is not None:  # the service chose the value
            unclear = f"the call did not say which '{name}'"
            continue
        as_number = name in contract.numbers or _is_number(theirs) or _is_number(ours)
        ignore_case = name in contract.ignore_case
        if canonical_value(theirs, as_number=as_number, ignore_case=ignore_case) != (
            canonical_value(ours, as_number=as_number, ignore_case=ignore_case)
        ):
            if canonical_value(theirs, as_number=True, ignore_case=True) != (
                canonical_value(ours, as_number=True, ignore_case=True)
            ):
                return "other", ""
            similar = True
    if unclear:
        return "partial", unclear
    return ("similar" if similar else "same"), ""


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)
