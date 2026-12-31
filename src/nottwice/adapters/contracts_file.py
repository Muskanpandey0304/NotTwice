"""Read tool contracts from a TOML file (used by the MCP proxy).

[tools.refund]
kind = "keyed"
identify = ["order_id", "amount"]
key_param = "idempotency_key"

[tools.create_ticket]
kind = "lookup"
identify = ["customer_id", "category"]
lookup_tool = "find_tickets"
lookup_args = ["customer_id"]
settle_seconds = 60
on_not_found = "ask"  # the default; "resend" only if late requests cannot run
# Only if the service supports them (see contracts.py):
# ref_param = "reference"
# expiry_param = "valid_until"
# expires_after = 30
# as_of_field = "as_of"  # the lookup reply says up to what time it is complete
# If the lookup reply is shaped differently (a dot goes one level down):
# items_field = "data.tickets"            # the list of items; "items" if not given
# time_field = "createdAt"                # when an item was made; "created_at" if not given
# item_fields = { customer_id = "owner.id" }  # an item's name for an argument

[tools.send_sms]
kind = "blind"
identify = ["customer_id", "template"]
# Values in `identify` must match exactly. For any kind, these loosen that:
# numbers = ["amount"]       # quantities even when given as text ("10.00")
# ignore_case = ["template"]  # capitals do not matter
# redact = ["card"]           # sent, but never written to the journal
# redact_result = ["card.token"]  # a reply field the journal does not keep

Every other setting of a contract can be given too, such as max_attempts, backoff_seconds,
clock_skew_seconds or max_looks (see contracts.py). A key that is not a setting of the
tool's kind is an error, so a misspelt one cannot quietly leave a check out.
"""

from __future__ import annotations

import difflib
import tomllib
import types
from collections.abc import Mapping
from dataclasses import MISSING, fields
from pathlib import Path
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints

from nottwice.core import Blind, Contract, Keyed, Lookup, Natural

KINDS: dict[str, type[Contract]] = {
    "keyed": Keyed,
    "lookup": Lookup,
    "blind": Blind,
    "natural": Natural,
}
# Allowed to be left out of a file although the contract itself has no default for it.
_FILE_DEFAULTS: dict[str, Any] = {"lookup_args": []}


def contract_from(name: str, raw: dict[str, Any]) -> Contract:
    """The contract a file's entry describes. Every field of the contract can be set, and a
    key that is not one is refused: a misspelt `as_of_field` would otherwise turn off the
    freshness check without a word."""
    try:
        return _contract(raw)
    except ValueError as error:
        raise ValueError(f"tool {name}: {error}") from error


def _contract(raw: dict[str, Any]) -> Contract:
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ValueError(f"kind must be keyed, lookup, blind or natural, not {kind!r}")
    cls = KINDS[kind]
    known = {f.name: f for f in fields(cls)}
    unknown = sorted(set(raw) - set(known) - {"kind"})
    if unknown:
        raise ValueError("; ".join(_unknown(key, kind, known) for key in unknown))
    hints = get_type_hints(cls)
    values: dict[str, Any] = {}
    for field_name, declared in known.items():
        if field_name in raw:
            values[field_name] = _value(field_name, hints[field_name], raw[field_name])
        elif field_name in _FILE_DEFAULTS:
            values[field_name] = _value(field_name, hints[field_name], _FILE_DEFAULTS[field_name])
        elif declared.default is MISSING and declared.default_factory is MISSING:
            raise ValueError(f"'{field_name}' is missing")
    if not values.get("identify"):
        raise ValueError("'identify' must list at least one argument")
    return cls(**values)


def _unknown(key: str, kind: str, known: Mapping[str, Any]) -> str:
    close = difflib.get_close_matches(key, known, n=1)
    hint = f" (did you mean '{close[0]}'?)" if close else ""
    return f"'{key}' is not a setting of a {kind} contract{hint}"


def _value(name: str, hint: Any, value: Any) -> Any:
    """`value` from the file, checked against the type the contract declares for it."""
    origin = get_origin(hint)
    if origin in (Union, types.UnionType):  # X | None: TOML has no null, so it is X
        (hint,) = [option for option in get_args(hint) if option is not type(None)]
        origin = get_origin(hint)
    if hint is str:
        if isinstance(value, str):
            return value
        raise ValueError(f"'{name}' must be text")
    if hint is float:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return float(value)
        raise ValueError(f"'{name}' must be a number")
    if hint is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        raise ValueError(f"'{name}' must be a whole number")
    if origin is tuple:
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return tuple(value)
        raise ValueError(f"'{name}' must be a list of names")
    if origin is Literal:
        if value in get_args(hint):
            return value
        allowed = " or ".join(repr(option) for option in get_args(hint))
        raise ValueError(f"'{name}' must be {allowed}, not {value!r}")
    if origin is Mapping:
        if isinstance(value, dict) and all(isinstance(v, str) for v in value.values()):
            return {str(k): v for k, v in value.items()}
        raise ValueError(f"'{name}' must be a table of names")
    raise TypeError(f"no way to read a contract field of type {hint}")  # a new field type


def load_contracts(path: Path) -> dict[str, Contract]:
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    return {name: contract_from(name, entry) for name, entry in raw.get("tools", {}).items()}
