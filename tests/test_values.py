"""The journal keeps a tool's arguments exactly, or refuses them before anything is sent."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from nottwice import Keyed
from nottwice.adapters.functions import GuardedTools
from nottwice.core.values import Unrecordable, record, record_args, restore

from .fakes import FakeClock

_leaves = (
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False)
    | st.text()
    | st.decimals(allow_nan=False, allow_infinity=False)
    | st.datetimes()
    | st.datetimes(timezones=st.just(UTC))
    | st.dates()
    | st.times()
    | st.uuids()
    | st.binary()
)
_hashable = st.recursive(_leaves, lambda inner: st.tuples(inner, inner), max_leaves=5)
_values = st.recursive(
    _leaves,
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.tuples(inner, inner)
        | st.dictionaries(st.text(), inner, max_size=3)
        | st.dictionaries(st.integers(), inner, max_size=3)
        | st.frozensets(_hashable, max_size=3)
    ),
    max_leaves=12,
)


@given(_values)
def test_a_recorded_value_comes_back_equal_and_of_the_same_type(value: Any) -> None:
    back = restore(json.loads(json.dumps(record(value), sort_keys=True)))
    assert back == value
    assert type(back) is type(value)


def test_a_dict_that_uses_the_tag_itself_comes_back_unchanged() -> None:
    value = {"__nottwice__": "decimal", "value": "1"}
    assert restore(json.loads(json.dumps(record(value)))) == value


def test_an_argument_that_cannot_be_kept_exactly_is_named() -> None:
    with pytest.raises(Unrecordable, match=r"argument 'when'\[0\] is a timedelta"):
        record_args({"when": [timedelta(days=1)]})
    assert record(timedelta(days=1), lenient=True) == "1 day, 0:00:00"


REFUND = {
    "order_id": UUID(int=7),
    "amount": Decimal("10.00"),
    "on": date(2026, 12, 30),
    "at": datetime(2026, 12, 30, 9, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))),
    "slot": time(9, 30),
    "lines": ("a", "b"),
}


def _refunds(journal: Path, fail_first: int) -> tuple[GuardedTools, list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []
    tools = GuardedTools(journal, clock=FakeClock())

    @tools.guarded(Keyed(identify=("order_id", "amount")))
    def refund(
        order_id: UUID,
        amount: Decimal,
        on: date,
        at: datetime,
        slot: time,
        lines: tuple[str, ...],
        idempotency_key: str,
    ) -> dict[str, Any]:
        seen.append({"order_id": order_id, "amount": amount, "on": on, "at": at})
        seen[-1].update(slot=slot, lines=lines)
        if len(seen) <= fail_first:
            raise TimeoutError("no answer")
        return {"refunded": amount}

    return tools, seen


def test_the_tool_gets_its_arguments_as_given_on_the_first_send_and_on_a_resend(
    tmp_path: Path,
) -> None:
    tools, seen = _refunds(tmp_path / "j.db", fail_first=1)
    receipt = tools.call("refund", REFUND)
    assert receipt.status == "done"
    assert seen == [REFUND, REFUND]
    for sent in seen:
        assert {name: type(value) for name, value in sent.items()} == {
            name: type(value) for name, value in REFUND.items()
        }
    assert receipt.result == {"refunded": Decimal("10.00")}


def test_an_argument_the_journal_cannot_keep_stops_the_call_before_it_is_sent(
    tmp_path: Path,
) -> None:
    tools, seen = _refunds(tmp_path / "j.db", fail_first=0)
    with pytest.raises(Unrecordable, match="argument 'slot' is a timedelta"):
        tools.call("refund", {**REFUND, "slot": timedelta(hours=9)})
    assert seen == []
    assert tools.guard.actions() == []
