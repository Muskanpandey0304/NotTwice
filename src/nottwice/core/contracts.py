"""Tool contracts: what a tool allows the guard to do when an outcome is unknown.

- Keyed:   the server ignores a repeated idempotency key, so retrying with the same key is safe.
- Lookup:  no key, but the effect can be found with a read tool once `settle_seconds` have
           passed since the request was sent.
- Blind:   no key and no lookup. After an unknown outcome, only a person can tell.
- Natural: doing it again changes nothing (setting an address, cancelling an order).

A Lookup tool without a known settle time must be declared Blind: checking alone cannot
give exactly-once behaviour without a bound on how long a request can stay in flight.

Finding nothing does not show the request will never arrive. So the guard resends only
with proof: a Keyed server ignores the second copy, and for a Lookup tool the default is
`on_not_found="ask"`, which gives the decision to a person. Set "resend" only when the
service guarantees that a request older than `settle_seconds` can no longer run, or when a
duplicate is cheaper than asking.

A Lookup tool can make "not found" into proof, if the service cooperates:

- `ref_param`: the guard sends its own action ID in this argument and the service stores it,
  so a lookup finds exactly this action and not a similar one.
- `expiry_param`: the guard sends a deadline (seconds on the guard's clock) in this argument
  and the service refuses a request that arrives after it. A lookup made `settle_seconds`
  after sending, which is after the deadline, then settles the question: found means done,
  and not found is safe to resend. `settle_seconds - expires_after` must cover clock skew
  and the delay before a write shows up in lookups.
- `as_of_field`: the lookup reply says, in this field, up to what time (on the guard's clock)
  it is complete. An empty answer then counts only if it is newer than the last moment the
  request could have run. An older one is read again, up to `max_looks` times in all, and
  after that a person decides. Without this field the guard has to trust that lookups are
  never later than the settle time.

A lookup reply is expected to hold a list under `items_field`, each item with a
`time_field` and the identifying fields. `item_fields` gives the name an item uses where it
differs from the argument's. A reply that cannot be read goes to a person (see lookup.py).

Every contract names the arguments that identify an action (`identify`). Their values must
match exactly, apart from spaces and the way a number is written. `numbers` names those of
them that are quantities even when given as text ("10.00"), and `ignore_case` those where
capitals do not matter (see identity.py).

`redact` names arguments, such as a card number, that the journal must not keep. They are
sent as given, but only this process remembers them, and only until the action is done or
failed. An action that has to be sent again after they are gone (after a crash, say) goes
to a person instead. They cannot identify an action or be used for a lookup, since both
need values from the journal.

`redact_result` names fields of the tool's reply (a dot goes one level down, as in
"card.number") that the journal must not keep either. The call that got the reply sees
them in its receipt; an answer given later from the journal, to a retry say, shows
`<redacted>`.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal, cast

REDACTED = "<redacted>"  # what the journal keeps in place of a redacted argument


def _check_loose_fields(identify: tuple[str, ...], *loose: tuple[str, ...]) -> None:
    unknown = [name for names in loose for name in names if name not in identify]
    if unknown:
        raise ValueError(f"not in identify: {', '.join(unknown)}")


def _check_redact(redact: tuple[str, ...], *needed: tuple[str, ...]) -> None:
    """Refuse to hide an argument that the guard has to read back from the journal."""
    kept = [name for name in redact if any(name in names for names in needed)]
    if kept:
        raise ValueError(f"cannot redact what identifies or looks up an action: {', '.join(kept)}")


@dataclass(frozen=True)
class Keyed:
    identify: tuple[str, ...]
    key_param: str = "idempotency_key"
    max_attempts: int = 6
    backoff_seconds: float = 2.0
    numbers: tuple[str, ...] = ()
    ignore_case: tuple[str, ...] = ()
    redact: tuple[str, ...] = ()
    redact_result: tuple[str, ...] = ()

    kind = "keyed"

    def __post_init__(self) -> None:
        _check_loose_fields(self.identify, self.numbers, self.ignore_case)
        _check_redact(self.redact, self.identify)


@dataclass(frozen=True)
class Lookup:
    identify: tuple[str, ...]
    lookup_tool: str
    lookup_args: tuple[str, ...]
    settle_seconds: float
    time_field: str = "created_at"
    clock_skew_seconds: float = 0.0
    max_attempts: int = 2
    on_not_found: Literal["ask", "resend"] = "ask"
    ref_param: str | None = None
    expiry_param: str | None = None
    expires_after: float = 0.0
    as_of_field: str | None = None
    max_looks: int = 3
    numbers: tuple[str, ...] = ()
    ignore_case: tuple[str, ...] = ()
    redact: tuple[str, ...] = ()
    redact_result: tuple[str, ...] = ()
    items_field: str = "items"  # where the lookup reply has its list
    item_fields: Mapping[str, str] = field(default_factory=dict)  # argument -> name in an item

    kind = "lookup"

    def __post_init__(self) -> None:
        _check_loose_fields(self.identify, self.numbers, self.ignore_case)
        _check_redact(self.redact, self.identify, self.lookup_args)
        held = (*self.identify, self.ref_param)
        unknown = [name for name in self.item_fields if name not in held]
        if unknown:
            raise ValueError(f"item_fields names no identifying field: {', '.join(unknown)}")
        if self.settle_seconds <= 0:
            raise ValueError("a Lookup contract needs a positive settle time; otherwise use Blind")
        if self.on_not_found not in ("ask", "resend"):
            raise ValueError(f"on_not_found must be 'ask' or 'resend', not {self.on_not_found!r}")
        if self.expiry_param and not 0 < self.expires_after < self.settle_seconds:
            raise ValueError("expires_after must be above 0 and below settle_seconds")
        if self.max_looks < 1:
            raise ValueError("max_looks must be at least 1")

    @property
    def may_resend(self) -> bool:
        """True when an empty lookup is enough to send the request again."""
        return self.on_not_found == "resend" or self.expiry_param is not None


@dataclass(frozen=True)
class Blind:
    identify: tuple[str, ...]
    numbers: tuple[str, ...] = ()
    ignore_case: tuple[str, ...] = ()
    redact: tuple[str, ...] = ()
    redact_result: tuple[str, ...] = ()

    kind = "blind"

    def __post_init__(self) -> None:
        _check_loose_fields(self.identify, self.numbers, self.ignore_case)
        _check_redact(self.redact, self.identify)


@dataclass(frozen=True)
class Natural:
    identify: tuple[str, ...]
    max_attempts: int = 4
    backoff_seconds: float = 2.0
    numbers: tuple[str, ...] = ()
    ignore_case: tuple[str, ...] = ()
    redact: tuple[str, ...] = ()
    redact_result: tuple[str, ...] = ()

    kind = "natural"

    def __post_init__(self) -> None:
        _check_loose_fields(self.identify, self.numbers, self.ignore_case)
        _check_redact(self.redact, self.identify)


Contract = Keyed | Lookup | Blind | Natural


def without(data: Mapping[str, Any], paths: Collection[str]) -> dict[str, Any]:
    """A copy of `data` with the value at each of `paths` (a name, or a dotted path through
    objects) replaced by REDACTED. A path that is not there is left out."""
    copy = dict(data)
    for path in paths:
        if path in copy:
            copy[path] = REDACTED
            continue
        head, dot, rest = path.partition(".")
        if dot and isinstance(copy.get(head), Mapping):
            copy[head] = without(cast(Mapping[str, Any], copy[head]), [rest])
    return copy


def with_numbers(contract: Contract, names: Collection[str]) -> Contract:
    """The contract, reading those of its identifying fields that are in `names` as numbers.
    For an adapter that knows from a tool's declaration which arguments are numbers."""
    more = tuple(n for n in contract.identify if n in names and n not in contract.numbers)
    return replace(contract, numbers=contract.numbers + more) if more else contract
