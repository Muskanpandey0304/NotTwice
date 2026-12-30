"""Recording a tool's arguments in the journal so that they come back exactly as given.

The guard sends what the journal holds, on the first try and on every resend after a crash,
so an argument must come back from the journal as the same value. Plain JSON cannot do that
for some common types: a Decimal or a datetime would come back as text, a tuple as a list.
Those are recorded with a tag. Values that are neither JSON nor one of these are refused
before anything is sent: written down as text, a resend would send something else.

Subclasses of str, int and float (such as enums based on them) come back as the base type,
which is equal to them.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

_TAG = "__nottwice__"


class Unrecordable(TypeError):
    """An argument the journal cannot keep exactly."""


def record(value: Any, *, where: str = "value", lenient: bool = False) -> Any:
    """A JSON-ready form of `value` that `restore` turns back into an equal value. With
    `lenient`, what cannot be kept exactly is kept as text (for results, which are only
    shown); otherwise it raises Unrecordable."""

    def again(item: Any, at: str) -> Any:
        return record(item, where=at, lenient=lenient)

    if value is None or isinstance(value, bool | str | int | float):
        return value
    if isinstance(value, list):
        return [again(item, f"{where}[{i}]") for i, item in enumerate(value)]
    if isinstance(value, Mapping):
        if all(isinstance(key, str) for key in value) and _TAG not in value:
            return {key: again(item, f"{where}.{key}") for key, item in value.items()}
        pairs = [[again(k, f"{where} key"), again(v, f"{where}[{k!r}]")] for k, v in value.items()]
        return _tagged("dict", pairs)
    if isinstance(value, tuple):
        return _tagged("tuple", [again(item, f"{where}[{i}]") for i, item in enumerate(value)])
    if isinstance(value, set | frozenset):
        kind = "frozenset" if isinstance(value, frozenset) else "set"
        return _tagged(kind, [again(item, f"{where} item") for item in value])
    if isinstance(value, Decimal):
        return _tagged("decimal", str(value))
    if isinstance(value, datetime):  # before date: a datetime is a date too
        return _tagged("datetime", value.isoformat())
    if isinstance(value, date):
        return _tagged("date", value.isoformat())
    if isinstance(value, time):
        return _tagged("time", value.isoformat())
    if isinstance(value, UUID):
        return _tagged("uuid", str(value))
    if isinstance(value, bytes):
        return _tagged("bytes", base64.b64encode(value).decode("ascii"))
    if lenient:
        return str(value)
    raise Unrecordable(
        f"{where} is a {type(value).__name__}, which the journal cannot keep exactly, so a "
        "resend could not repeat it. Pass it as text, a number, a list or a dict."
    )


def record_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """A tool call's arguments, recorded; raises Unrecordable naming the argument."""
    return {name: record(value, where=f"argument {name!r}") for name, value in args.items()}


def restore(value: Any) -> Any:
    """The value `record` was given."""
    if isinstance(value, list):
        return [restore(item) for item in value]
    if not isinstance(value, dict):
        return value
    if set(value) != {_TAG, "value"}:
        return {key: restore(item) for key, item in value.items()}
    kind, data = value[_TAG], value["value"]
    if kind == "dict":
        return {restore(k): restore(v) for k, v in data}
    if kind == "tuple":
        return tuple(restore(item) for item in data)
    if kind == "set":
        return {restore(item) for item in data}
    if kind == "frozenset":
        return frozenset(restore(item) for item in data)
    if kind == "decimal":
        return Decimal(data)
    if kind == "datetime":
        return datetime.fromisoformat(data)
    if kind == "date":
        return date.fromisoformat(data)
    if kind == "time":
        return time.fromisoformat(data)
    if kind == "uuid":
        return UUID(data)
    if kind == "bytes":
        return base64.b64decode(data)
    raise ValueError(f"the journal holds a value of an unknown kind: {kind!r}")


def _tagged(kind: str, data: Any) -> dict[str, Any]:
    return {_TAG: kind, "value": data}
