"""Calls for different actions run at the same time; calls for one action take turns.

Each test that needs two calls to overlap makes each one wait for the other. If the guard
made them take turns, the first would wait for ever, so a timeout stands for "they did not
overlap".
"""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from nottwice import Keyed
from nottwice.adapters.functions import GuardedTools

PATIENCE = 10.0  # seconds a test waits for something that should happen at once


def _together(tools: GuardedTools, refunds: list[dict[str, Any]]) -> list[Any]:
    """Call `refund` with each of `refunds`, each from its own thread, and return the receipts.
    An error in a thread is raised here."""
    with ThreadPoolExecutor(len(refunds)) as pool:
        return list(pool.map(lambda args: tools.call("refund", args), refunds))


def _other(order_id: str) -> str:
    return "2" if order_id == "1" else "1"


def test_calls_for_different_actions_run_at_the_same_time(tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")
    arrived = {"1": threading.Event(), "2": threading.Event()}

    @tools.guarded(Keyed(identify=("order_id",)))
    def refund(order_id: str, idempotency_key: str) -> dict[str, Any]:
        arrived[order_id].set()
        return {"overlapped": arrived[_other(order_id)].wait(PATIENCE)}

    first, second = _together(tools, [{"order_id": "1"}, {"order_id": "2"}])
    assert first.result == second.result == {"overlapped": True}


def test_calls_for_one_action_take_turns(tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")
    inside, most, lock = 0, 0, threading.Lock()

    @tools.guarded(Keyed(identify=("order_id",)))
    def refund(order_id: str, idempotency_key: str) -> dict[str, Any]:
        nonlocal inside, most
        with lock:
            inside += 1
            most = max(most, inside)
        time.sleep(0.2)
        with lock:
            inside -= 1
        return {}

    _together(tools, [{"order_id": "1"}] * 3)
    assert most == 1  # never two at once for the same order
    # Each waited for the one before, saw it done, and so asked for one more.
    assert [a.occurrence for a in tools.guard.actions()] == [1, 2, 3]


def test_async_calls_for_different_actions_run_at_the_same_time(tmp_path: Path) -> None:
    tools = GuardedTools(tmp_path / "j.db")

    async def main() -> list[Any]:
        arrived = {"1": asyncio.Event(), "2": asyncio.Event()}

        @tools.guarded(Keyed(identify=("order_id",)))
        async def refund(order_id: str, idempotency_key: str) -> dict[str, Any]:
            arrived[order_id].set()
            await asyncio.wait_for(arrived[_other(order_id)].wait(), PATIENCE)
            return {"overlapped": True}

        return list(
            await asyncio.gather(
                tools.acall("refund", {"order_id": "1"}), tools.acall("refund", {"order_id": "2"})
            )
        )

    first, second = asyncio.run(main())
    assert first.result == second.result == {"overlapped": True}


class _WaitsForTheEmail:
    """A clock whose waiting ends once the email has gone out, or after PATIENCE."""

    def __init__(self) -> None:
        self.email_sent = threading.Event()

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        self.email_sent.wait(PATIENCE)


def test_a_slow_settle_holds_up_only_its_own_action(tmp_path: Path) -> None:
    """A refund whose first answer is lost waits out its backoff before retrying. An email
    asked for meanwhile goes out at once: the refund's wait ends only when it has."""
    clock = _WaitsForTheEmail()
    tools = GuardedTools(tmp_path / "j.db", clock=clock)
    first_sent, retried = threading.Event(), threading.Event()
    refunds: list[str] = []

    @tools.guarded(Keyed(identify=("order_id",)))
    def refund(order_id: str, idempotency_key: str) -> dict[str, Any]:
        refunds.append(idempotency_key)
        if len(refunds) == 1:
            first_sent.set()
            raise TimeoutError("no answer")  # the guard waits out its backoff, then retries
        retried.set()
        return {}

    @tools.guarded(Keyed(identify=("to",)))
    def send_email(to: str, idempotency_key: str) -> dict[str, Any]:
        return {"sent_before_the_retry": not retried.is_set()}

    with ThreadPoolExecutor(1) as pool:
        slow = pool.submit(tools.call, "refund", {"order_id": "1"})
        assert first_sent.wait(PATIENCE)
        email = tools.call("send_email", {"to": "a@example.com"})
        clock.email_sent.set()
        slow.result()
    assert email.result == {"sent_before_the_retry": True}
    assert len(refunds) == 2
    assert len(set(refunds)) == 1  # the retry carried the same key
