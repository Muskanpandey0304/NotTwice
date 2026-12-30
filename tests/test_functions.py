"""Guarding plain Python functions: what carries over from one run to the next, and async
tools."""

from __future__ import annotations

import asyncio
import functools
import threading
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import pytest

from nottwice import Blind, Keyed, Lookup
from nottwice.adapters.functions import GuardedTools, ToolRejected

from .fakes import FakeClock

REFUND = {"order_id": "1042", "amount": 10}


def _tools(journal: Path, refunds: list[int], task: str | None = None) -> GuardedTools:
    """A new process, as far as the journal can tell."""
    tools = GuardedTools(journal, task=task)

    @tools.guarded(Keyed(identify=("order_id", "amount")))
    def refund(order_id: str, amount: int, idempotency_key: str) -> dict[str, Any]:
        refunds.append(amount)
        return {}

    tools.recover()
    return tools


def test_the_same_action_in_a_later_run_is_carried_out(tmp_path: Path) -> None:
    refunds: list[int] = []
    for _ in range(3):
        receipt = _tools(tmp_path / "j.db", refunds).call("refund", REFUND)
        assert (receipt.status, receipt.decision) == ("done", "new")
    assert len(refunds) == 3


def test_a_restarted_task_does_not_repeat_what_it_did(tmp_path: Path) -> None:
    refunds: list[int] = []
    journal = tmp_path / "j.db"
    _tools(journal, refunds, task="ticket-7").call("refund", REFUND)
    again = _tools(journal, refunds, task="ticket-7").call("refund", REFUND)
    assert (again.status, again.decision) == ("done", "replay")
    assert len(refunds) == 1
    assert _tools(journal, refunds, task="ticket-8").call("refund", REFUND).decision == "new"
    assert len(refunds) == 2


def test_a_run_that_dies_before_the_answer_is_not_repeated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refunds: list[int] = []
    journal = tmp_path / "j.db"
    tools = _tools(journal, refunds)

    def die(**_: Any) -> None:
        raise KeyboardInterrupt  # the refund is made and recorded, but never answered

    monkeypatch.setattr(tools.guard.journal, "record_call", die)
    with pytest.raises(KeyboardInterrupt):
        tools.call("refund", REFUND)
    receipt = _tools(journal, refunds).call("refund", REFUND)
    assert (receipt.status, receipt.decision) == ("done", "replay")
    assert len(refunds) == 1


# ---- arguments ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "named"),
    [({**REFUND, "note": "agreed"}, "note"), ({"order_id": "1042"}, "amount")],
    ids=["one the tool does not have", "a required one left out"],
)
def test_bad_arguments_are_refused_at_once(
    tmp_path: Path, args: dict[str, Any], named: str
) -> None:
    clock, refunds = FakeClock(), list[int]()
    tools = GuardedTools(tmp_path / "j.db", clock=clock)

    @tools.guarded(Keyed(identify=("order_id", "amount")))
    def refund(order_id: str, amount: int, idempotency_key: str) -> None:
        refunds.append(amount)

    receipt = tools.call("refund", args)
    assert receipt.status == "not_done"
    assert named in receipt.note  # the model learns what to correct
    assert (refunds, clock.now()) == ([], 0.0)  # nothing ran, and nothing was waited for
    assert tools.call("refund", REFUND).status == "done"
    assert refunds == [10]


def test_a_decorator_may_fill_in_an_argument(tmp_path: Path) -> None:
    def with_region(function: Any) -> Any:
        @functools.wraps(function)
        def wrapper(**kwargs: Any) -> Any:
            return function(region="eu", **kwargs)

        return wrapper

    tools = GuardedTools(tmp_path / "j.db")
    sent: list[tuple[str, str]] = []

    @tools.guarded(Blind(identify=("to",)))
    @with_region
    def send_email(region: str, to: str) -> None:
        sent.append((region, to))

    assert tools.call("send_email", {"to": "a"}).status == "done"
    assert tools.call("send_email", {"to": "b", "cc": "c"}).status == "not_done"
    assert sent == [("eu", "a")]


def test_a_tool_may_have_its_own_request_id_argument(tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")
    cancelled: list[str] = []

    @tools.guarded(Blind(identify=("request_id",)))
    def cancel_request(request_id: str) -> None:
        cancelled.append(request_id)
        if request_id == "R1":
            raise TimeoutError

    assert tools.call("cancel_request", {"request_id": "R1"}).status == "needs_human"
    other = tools.call("cancel_request", {"request_id": "R2"})
    assert (other.status, other.decision) == ("done", "new")  # not a repeat of R1
    assert cancelled == ["R1", "R2"]


def test_values_that_only_look_alike_are_separate_actions(tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")
    released: list[str] = []

    @tools.guarded(Blind(identify=("version",)))
    def release(version: str) -> None:
        released.append(version)
        raise TimeoutError  # unanswered, so a repeat of it would be held back

    tools.call("release", {"version": "1.1"})
    assert tools.call("release", {"version": "1.10"}).decision == "new"
    assert released == ["1.1", "1.10"]


def test_a_declared_number_written_differently_is_the_same_action(tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")
    paid: list[Any] = []

    @tools.guarded(Blind(identify=("order_id", "amount")))
    def pay(order_id: str, amount: float | None = None) -> None:
        paid.append(amount)
        raise TimeoutError

    tools.call("pay", {"order_id": "1", "amount": 10})
    assert tools.call("pay", {"order_id": "1", "amount": "10.00"}).decision == "retry"
    assert paid == [10]


# ---- async tools -------------------------------------------------------------------------


class Died(BaseException):
    """Stands for a process that stops in the middle of a call."""


def _mail(journal: Path, sent: list[str]) -> GuardedTools:
    tools = GuardedTools(journal)

    @tools.guarded(Blind(identify=("to",)))
    async def send_email(to: str) -> dict[str, str]:
        await asyncio.sleep(0)
        sent.append(to)
        return {"id": "m1"}

    return tools


def test_an_async_tool_is_run_not_just_started(tmp_path: Path) -> None:
    sent: list[str] = []
    receipt = _mail(tmp_path / "j.db", sent).call("send_email", {"to": "a@x.com"})
    assert (receipt.status, receipt.result) == ("done", {"id": "m1"})
    assert sent == ["a@x.com"]


@pytest.mark.parametrize(
    ("error", "status"), [(TimeoutError, "needs_human"), (ToolRejected, "not_done")]
)
def test_an_async_tool_signals_by_raising(
    tmp_path: Path, error: type[Exception], status: str
) -> None:
    tools = GuardedTools(tmp_path / "j.db")

    @tools.guarded(Blind(identify=("to",)))
    async def send_email(to: str) -> None:
        raise error("no")

    assert tools.call("send_email", {"to": "a"}).status == status


def test_call_refuses_inside_an_event_loop_before_doing_anything(tmp_path: Path) -> None:
    sent: list[str] = []
    tools = _mail(tmp_path / "j.db", sent)

    async def main() -> None:
        with pytest.raises(RuntimeError, match="acall"):
            tools.call("send_email", {"to": "a"})
        with pytest.raises(RuntimeError, match="arecover"):
            tools.recover()

    asyncio.run(main())
    assert sent == []
    assert tools.guard.actions() == []


def test_a_coroutine_returned_to_a_blocking_call_in_a_loop_fails_at_once(tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")
    sent: list[str] = []

    async def post(to: str) -> None:
        sent.append(to)

    @tools.guarded(Keyed(identify=("to",)))
    def send_email(to: str, idempotency_key: str) -> Coroutine[Any, Any, None]:
        return post(to)  # not `async def`, so nothing shows that it is async

    async def main() -> None:
        assert tools.call("send_email", {"to": "a"}).status == "not_done"
        assert sent == []
        assert (await tools.acall("send_email", {"to": "a"})).status == "done"

    asyncio.run(main())
    assert sent == ["a"]


def test_acall_runs_async_tools_on_the_callers_loop(tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")
    loops: list[asyncio.AbstractEventLoop] = []

    @tools.guarded(Blind(identify=("to",)))
    async def send_email(to: str) -> None:
        loops.append(asyncio.get_running_loop())

    async def main() -> None:
        receipts = await asyncio.gather(
            *(tools.acall("send_email", {"to": str(n)}) for n in range(20))
        )
        assert [r.status for r in receipts] == ["done"] * 20
        assert set(loops) == {asyncio.get_running_loop()}

    asyncio.run(main())


def test_a_cancelled_acall_is_not_taken_as_answered(tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")
    sent: list[str] = []

    async def main() -> None:
        started, release = asyncio.Event(), asyncio.Event()

        @tools.guarded(Blind(identify=("to",)))
        async def send_email(to: str) -> None:
            started.set()
            await release.wait()
            sent.append(to)

        first = asyncio.create_task(tools.acall("send_email", {"to": "a"}))
        await started.wait()
        assert tools.report("done").status == "needs_human"  # safe to ask during a call
        first.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        receipt = await tools.acall("send_email", {"to": "a"})
        assert (receipt.status, receipt.decision) == ("done", "retry")

    asyncio.run(main())
    assert sent == ["a"]


def test_a_tool_that_awaits_a_guarded_call_gets_an_error_not_a_hang(tmp_path: Path) -> None:
    tools = _mail(tmp_path / "j.db", [])

    @tools.guarded(Blind(identify=("to",)))
    async def outer(to: str) -> None:
        await tools.acall("send_email", {"to": to})

    async def main() -> None:
        receipt = await asyncio.wait_for(tools.acall("outer", {"to": "a"}), timeout=10)
        assert receipt.status == "needs_human"

    asyncio.run(main())
    assert [a.tool for a in tools.guard.actions()] == ["outer"]  # the inner call never started


def test_arecover_settles_what_a_dead_run_left(tmp_path: Path) -> None:
    keys: list[str] = []

    def shop() -> GuardedTools:
        tools = GuardedTools(tmp_path / "j.db")

        @tools.guarded(Keyed(identify=("order_id",)))
        async def refund(order_id: str, idempotency_key: str) -> None:
            keys.append(idempotency_key)
            if len(keys) == 1:
                raise Died

        return tools

    dead = shop()
    with pytest.raises(Died):
        dead.call("refund", {"order_id": "1"})
    dead.guard.journal.close()  # the process has died

    async def main() -> None:
        tools = shop()
        await tools.arecover()
        assert (await tools.acall("refund", {"order_id": "1"})).decision == "replay"

    asyncio.run(main())
    assert len(keys) == 2
    assert keys[0] == keys[1]  # resent under the same key


def test_calls_from_many_threads_take_turns(tmp_path: Path) -> None:
    refunds: list[int] = []
    tools = _tools(tmp_path / "j.db", refunds)
    errors: list[Exception] = []

    def worker(n: int) -> None:
        for i in range(25):
            try:
                tools.call("refund", {"order_id": f"{n}-{i}", "amount": 1})
                tools.report("done")
            except Exception as error:
                errors.append(error)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(refunds) == 200


# ---- a lookup tool that was never registered ----------------------------------------------

TICKETS = Lookup(
    identify=("customer_id",),
    lookup_tool="find_tickets",
    lookup_args=("customer_id",),
    settle_seconds=5,
)


def _forgetful(journal: Path, made: list[str]) -> GuardedTools:
    """Its Lookup contract names find_tickets, which nobody registered."""
    tools = GuardedTools(journal, clock=FakeClock())

    @tools.guarded(TICKETS)
    def create_ticket(customer_id: str) -> dict[str, Any]:
        made.append(customer_id)
        raise TimeoutError("no answer")

    return tools


def test_a_lookup_tool_that_is_not_registered_stops_the_call_before_anything_is_sent(
    tmp_path: Path,
) -> None:
    made: list[str] = []
    tools = _forgetful(tmp_path / "j.db", made)
    with pytest.raises(LookupError, match="'find_tickets' is not registered"):
        tools.call("create_ticket", {"customer_id": "c1"})
    with pytest.raises(LookupError, match="'find_tickets' is not registered"):
        tools.recover()
    assert made == []
    assert tools.guard.actions() == []


def test_a_lookup_tool_missing_at_settle_time_sends_the_action_to_a_person(
    tmp_path: Path,
) -> None:
    made: list[str] = []
    tools = _forgetful(tmp_path / "j.db", made)
    receipt = tools.guard.call("create_ticket", {"customer_id": "c1"})  # past the check
    assert receipt.status == "needs_human"
    [action] = tools.guard.actions()
    assert (action.state.value, action.detail) == ("escalated", "lookup failed")
    assert made == ["c1"]
