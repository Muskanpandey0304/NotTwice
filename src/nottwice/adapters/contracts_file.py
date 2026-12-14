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
"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

from nottwice.core import Blind, Contract, Keyed, Lookup, Natural


def contract_from(name: str, raw: dict[str, Any]) -> Contract:
    identify = tuple(str(field) for field in raw.get("identify", []))
    if not identify:
        raise ValueError(f"tool {name}: 'identify' must list at least one argument")
    try:
        contract = _contract(identify, raw)
        return replace(
            contract,
            numbers=tuple(str(field) for field in raw.get("numbers", [])),
            ignore_case=tuple(str(field) for field in raw.get("ignore_case", [])),
        )
    except ValueError as error:
        raise ValueError(f"tool {name}: {error}") from error


def _contract(identify: tuple[str, ...], raw: dict[str, Any]) -> Contract:
    kind = raw.get("kind")
    if kind == "keyed":
        return Keyed(identify, key_param=str(raw.get("key_param", "idempotency_key")))
    if kind == "lookup":
        return Lookup(
            identify,
            lookup_tool=str(raw["lookup_tool"]),
            lookup_args=tuple(raw.get("lookup_args", [])),
            settle_seconds=float(raw["settle_seconds"]),
            time_field=str(raw.get("time_field", "created_at")),
            clock_skew_seconds=float(raw.get("clock_skew_seconds", 0.0)),
            on_not_found=raw.get("on_not_found", "ask"),
            ref_param=raw.get("ref_param"),
            expiry_param=raw.get("expiry_param"),
            expires_after=float(raw.get("expires_after", 0.0)),
            as_of_field=raw.get("as_of_field"),
            max_looks=int(raw.get("max_looks", 3)),
            items_field=str(raw.get("items_field", "items")),
            item_fields={str(k): str(v) for k, v in raw.get("item_fields", {}).items()},
        )
    if kind == "blind":
        return Blind(identify)
    if kind == "natural":
        return Natural(identify)
    raise ValueError(f"kind must be keyed, lookup, blind or natural, not {kind!r}")


def load_contracts(path: Path) -> dict[str, Contract]:
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    return {name: contract_from(name, entry) for name, entry in raw.get("tools", {}).items()}
