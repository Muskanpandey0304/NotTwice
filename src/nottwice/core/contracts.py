"""Tool contracts: what a tool allows the guard to do when an outcome is unknown.

- Keyed:   the server ignores a repeated idempotency key, so retrying with the same key is safe.
- Lookup:  no key, but the effect can be found with a read tool once `settle_seconds` have
           passed since the request was sent.
- Blind:   no key and no lookup. After an unknown outcome, only a person can tell.
- Natural: doing it again changes nothing (setting an address, cancelling an order).

A Lookup tool without a known settle time must be declared Blind: checking alone cannot
give exactly-once behaviour without a bound on how long a request can stay in flight.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Keyed:
    identify: tuple[str, ...]
    key_param: str = "idempotency_key"
    max_attempts: int = 6
    backoff_seconds: float = 2.0

    kind = "keyed"


@dataclass(frozen=True)
class Lookup:
    identify: tuple[str, ...]
    lookup_tool: str
    lookup_args: tuple[str, ...]
    settle_seconds: float
    time_field: str = "created_at"
    clock_skew_seconds: float = 0.0
    max_attempts: int = 2

    kind = "lookup"

    def __post_init__(self) -> None:
        if self.settle_seconds <= 0:
            raise ValueError("a Lookup contract needs a positive settle time; otherwise use Blind")


@dataclass(frozen=True)
class Blind:
    identify: tuple[str, ...]

    kind = "blind"


@dataclass(frozen=True)
class Natural:
    identify: tuple[str, ...]
    max_attempts: int = 4
    backoff_seconds: float = 2.0

    kind = "natural"


Contract = Keyed | Lookup | Blind | Natural
