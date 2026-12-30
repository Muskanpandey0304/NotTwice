"""A call that a framework runs again: the guard knows it by the ID the caller gives."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from nottwice.core import Journal

from .fakes import Crash
from .test_functions import REFUND, _tools
from .test_guard import PAY, SMS, TICKET, make_guard


def test_a_call_run_again_gets_the_same_answer_and_sends_nothing() -> None:
    guard, server, _ = make_guard()
    first = guard.call("pay", PAY, turn=1, call_id="m1/call_0")
    again = guard.call("pay", PAY, turn=2, call_id="m1/call_0")
    assert (again.status, again.decision, again.result) == ("done", "rerun", first.result)
    assert again.note == first.note  # the agent never got the first one
    assert server.sends("pay") == 1


def test_another_call_id_is_another_request() -> None:
    guard, server, _ = make_guard()
    guard.call("pay", PAY, turn=1, call_id="m1/call_0")
    assert guard.call("pay", PAY, turn=2, call_id="m2/call_0").decision == "new"
    assert server.sends("pay") == 2


def test_two_identical_calls_in_one_message_stay_two_when_it_is_run_again() -> None:
    guard, server, _ = make_guard()
    for turn in (1, 2):  # the message, then the same message again
        for call_id in ("m1/call_0", "m1/call_1"):
            guard.call("pay", PAY, turn=turn, call_id=call_id)
    assert server.sends("pay") == 2


def test_a_call_id_that_was_given_to_another_action_is_not_believed() -> None:
    guard, server, _ = make_guard()
    guard.call("pay", PAY, turn=1, call_id="call_0")
    other = guard.call("pay", {**PAY, "order": "9"}, turn=2, call_id="call_0")
    assert (other.status, other.decision) == ("done", "new")
    assert server.sends("pay") == 2


def test_a_call_that_failed_is_sent_when_it_is_run_again() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["reject"]
    assert guard.call("pay", PAY, turn=1, call_id="m1/call_0").status == "not_done"
    assert guard.call("pay", PAY, turn=2, call_id="m1/call_0").status == "done"
    assert server.sends("pay") == 2
    assert len(server.effects) == 1


def test_a_call_that_waits_for_a_person_still_waits_when_it_is_run_again() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_reply"]
    assert guard.call("sms", SMS, turn=1, call_id="m1/call_0").status == "needs_human"
    again = guard.call("sms", SMS, turn=2, call_id="m1/call_0")
    assert (again.status, again.decision) == ("needs_human", "rerun")
    assert server.sends("sms") == 1


def test_the_id_of_a_call_that_matched_an_earlier_action_is_remembered_too() -> None:
    guard, server, _ = make_guard()
    guard.receipt_lost(guard.call("pay", PAY, turn=1))  # no ID, and no answer arrived
    assert guard.call("pay", PAY, turn=2, call_id="m2/call_0").decision == "retry"
    assert guard.call("pay", PAY, turn=3, call_id="m2/call_0").decision == "rerun"
    assert server.sends("pay") == 1


@pytest.mark.parametrize("one_task", [True, False])
def test_a_new_process_knows_the_call_by_its_id(one_task: bool, tmp_path: Path) -> None:
    path = tmp_path / "j.db"
    first, server, clock = make_guard(journal=Journal(path), session="s0", one_task=one_task)
    first.call("pay", PAY, call_id="m1/call_0")
    second, _, _ = make_guard(
        journal=Journal(path), session="s1", server=server, clock=clock, one_task=one_task
    )
    assert second.call("pay", PAY, call_id="m1/call_0").decision == "rerun"
    assert server.sends("pay") == 1


def test_a_call_that_died_while_sending_is_known_by_its_id(tmp_path: Path) -> None:
    path = tmp_path / "j.db"
    first, server, clock = make_guard(journal=Journal(path), session="s0", one_task=False)
    server.outcomes = ["crash"]  # the effect happens, then the process dies
    with pytest.raises(Crash):
        first.call("ticket", TICKET, call_id="m1/call_0")
    first.journal.close()  # the process has died
    second, _, _ = make_guard(
        journal=Journal(path), session="s1", server=server, clock=clock, one_task=False
    )
    second.recover()
    receipt = second.call("ticket", TICKET, call_id="m1/call_0")
    assert (receipt.status, receipt.decision) == ("done", "rerun")
    assert server.sends("ticket") == 1


def test_guarded_functions_take_the_call_id(tmp_path: Path) -> None:
    refunds: list[int] = []
    tools = _tools(tmp_path / "j.db", refunds)
    tools.call("refund", REFUND, call_id="m1/call_0")
    again = asyncio.run(tools.acall("refund", REFUND, call_id="m1/call_0"))
    assert again.decision == "rerun"
    assert refunds == [10]
