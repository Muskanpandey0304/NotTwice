"""Guarding plain Python functions: what carries over from one run to the next."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from nottwice import Keyed
from nottwice.adapters.functions import GuardedTools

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
