"""The guard's events as log records."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from nottwice.adapters.functions import GuardedTools
from nottwice.adapters.logs import log_events
from nottwice.core import Blind, Guard, Journal, Keyed

from .fakes import FakeClock, FakeServer

LOGGER = "nottwice.test"


def make_guard() -> tuple[Guard, FakeServer]:
    clock = FakeClock()
    server = FakeServer(clock)
    guard = Guard(
        journal=Journal(),
        transport=server,
        contracts={
            "pay": Keyed(identify=("order",)),
            "sms": Blind(identify=("customer",)),
        },
        clock=clock,
        scope="run1",
        session="s0",
        on_event=log_events(logging.getLogger(LOGGER)),
    )
    return guard, server


def _records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == LOGGER]


def test_decisions_and_results_are_logged_with_their_fields(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    guard, _ = make_guard()
    receipt = guard.call("pay", {"order": "7"})
    decision, done = _records(caplog)
    assert decision.levelno == logging.INFO
    assert decision.getMessage() == f"pay occurrence 1: new ({receipt.action_id})"
    assert getattr(decision, "nottwice.event") == "guard.decision"
    assert getattr(decision, "nottwice.action_id") == receipt.action_id
    assert "sending -> done" in done.getMessage()


def test_an_action_that_needs_a_person_is_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger=LOGGER)
    guard, server = make_guard()
    server.outcomes = ["lost_reply"]
    guard.call("sms", {"customer": "C1"})
    (warning,) = _records(caplog)  # nothing below WARNING
    assert warning.levelno == logging.WARNING
    assert "-> escalated" in warning.getMessage()
    assert "nottwice unresolved" in warning.getMessage()


def test_a_corrected_report_is_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger=LOGGER)
    guard, server = make_guard()
    server.outcomes = ["lost_reply"]
    guard.call("sms", {"customer": "C1"})
    caplog.clear()
    guard.check_report("done")
    (warning,) = _records(caplog)
    assert "the agent said 'done', but these are still open: sms(customer=C1)" in (
        warning.getMessage()
    )


def test_an_event_it_does_not_know_is_still_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    hook = log_events(logging.getLogger(LOGGER))
    hook("guard.decision", {})  # fields missing: logged, never raised
    hook("guard.something_new", {"odd": {1, 2}})
    first, second = _records(caplog)
    assert first.getMessage() == "guard.decision"
    assert second.getMessage() == "guard.something_new"
    assert isinstance(getattr(second, "nottwice.odd"), str)


def test_guarded_tools_pass_events_on(tmp_path: Path) -> None:
    events: list[tuple[str, dict[str, Any]]] = []
    with GuardedTools(
        tmp_path / "j.db", on_event=lambda kind, data: events.append((kind, data))
    ) as tools:

        @tools.guarded(Keyed(identify=("order",)))
        def refund(order: str, idempotency_key: str) -> dict[str, Any]:
            return {"refunded": order}

        assert tools.call("refund", {"order": "7"}).status == "done"
    assert [kind for kind, _ in events][:2] == ["guard.decision", "guard.state"]
