"""Canonical form of an action, used to tell whether two calls ask for the same thing.

Only the fields a contract declares as identifying are used. Free text such as an email
body is left out, because models reword it between attempts. Values are normalised:
"10", 10.0 and "$10.00" are the same amount; IDs ignore case and extra spaces.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

_NUMBER = re.compile(r"^[$€£₹]?\s*[-+]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")


def _plain(text: str) -> str | None:
    """Decimal text without exponent or trailing zeros: '10.50' -> '10.5', '1e2' -> '100'."""
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    result = format(value.normalize(), "f")
    return "0" if result in ("-0", "+0") else result


def canonical_value(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _plain(repr(value)) or repr(value)
    if isinstance(value, str):
        text = " ".join(value.split()).casefold()
        if _NUMBER.match(text):
            number = _plain(re.sub(r"[$€£₹,\s]", "", text))
            if number is not None:
                return number
        return text
    if isinstance(value, list | tuple | set | frozenset):
        items = [canonical_value(item) for item in value]
        return sorted(items, key=lambda item: json.dumps(item, sort_keys=True))
    if isinstance(value, Mapping):
        return {
            str(k): canonical_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
        }
    return " ".join(str(value).split()).casefold()


def identity_of(tool: str, args: Mapping[str, Any], fields: Iterable[str]) -> str:
    """Canonical JSON naming one kind of action, for example a refund of 10 on order 1042."""
    canonical = {name: canonical_value(args.get(name)) for name in fields}
    return json.dumps({"tool": tool, "fields": canonical}, sort_keys=True, separators=(",", ":"))


def action_id_of(scope: str, identity: str, occurrence: int) -> str:
    raw = f"{scope}\x1f{identity}\x1f{occurrence}".encode()
    return hashlib.sha256(raw).hexdigest()[:24]


def describe(tool: str, args: Mapping[str, Any], fields: Iterable[str]) -> str:
    """A short human-readable label, for receipts: refund(order_id=1042, amount=10)."""
    parts = ", ".join(f"{name}={args.get(name)}" for name in fields)
    return f"{tool}({parts})"
