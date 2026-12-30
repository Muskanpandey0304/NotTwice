"""Two workers on one journal: an action being carried out belongs to the worker doing it.

recover() is for actions that a process left when it died. It must not take an action from a
worker that is still alive and sending it, or that worker's request and the recovery's resend
both go out, and the first worker then finds its action changed under it.
"""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from nottwice import Keyed
from nottwice.adapters.functions import GuardedTools
from nottwice.core import Journal, State
from nottwice.core.journal import SCHEMA_VERSION, JournalTooNew

from .fakes import FakeClock

ORDER = {"order_id": "9"}


def _workers(path: Path, during_send: Any) -> tuple[GuardedTools, GuardedTools, list[str]]:
    """Two workers on one journal file, with no task name, as two processes would be. The
    first send runs `during_send(second)` while it is still on its way."""
    first, second = GuardedTools(path, clock=FakeClock()), GuardedTools(path, clock=FakeClock())
    sends: list[str] = []

    def charge(order_id: str, idempotency_key: str) -> dict[str, Any]:
        sends.append(idempotency_key)
        if len(sends) == 1:
            during_send(second)
        return {"charged": order_id}

    for tools in (first, second):
        tools.guarded(Keyed(identify=("order_id",)))(charge)
    return first, second, sends


def test_recovery_leaves_an_action_that_a_live_worker_is_sending(tmp_path: Path) -> None:
    first, _, sends = _workers(tmp_path / "j.db", lambda second: second.recover())
    receipt = first.call("charge", ORDER)
    assert receipt.status == "done"
    assert len(sends) == 1


def test_a_second_worker_asking_for_it_meanwhile_is_told_to_wait(tmp_path: Path) -> None:
    answers = []
    first, _, sends = _workers(
        tmp_path / "j.db", lambda second: answers.append(second.call("charge", ORDER))
    )
    assert first.call("charge", ORDER).status == "done"
    [meanwhile] = answers
    assert (meanwhile.status, meanwhile.decision) == ("needs_human", "replay")
    assert "Another worker is still carrying this out" in meanwhile.note
    assert len(sends) == 1


def test_an_action_left_by_a_worker_that_died_is_recovered(tmp_path: Path) -> None:
    path = tmp_path / "j.db"

    def die(second: GuardedTools) -> None:
        raise KeyboardInterrupt  # sent, and the process stops before it hears back

    first, second, sends = _workers(path, die)
    with contextlib.suppress(KeyboardInterrupt):
        first.call("charge", ORDER)
    first.guard.journal.close()  # the process is gone, and with it its hold on the action
    [settled] = second.guard.recover()
    assert settled.state == State.DONE
    assert len(sends) == 2  # the resend carries the same key, so the service ignores it
    assert len(set(sends)) == 1


def test_a_worker_hold_ends_with_its_journal(tmp_path: Path) -> None:
    path = tmp_path / "j.db"
    journal = Journal(path)
    hold = journal.presence_path
    assert hold is not None
    assert hold.exists()
    journal.close()
    assert not hold.exists()


def test_a_hold_file_left_behind_by_a_dead_worker_does_not_count(tmp_path: Path) -> None:
    path = tmp_path / "j.db"
    dead = Journal(path)
    hold = dead.presence_path
    assert hold is not None
    assert dead._presence is not None
    dead._presence.close()  # dies without cleaning up: the file stays, the lock goes
    assert hold.exists()
    assert not Journal(path).alive(dead.worker)
    assert not hold.exists()


def test_a_journal_made_before_owners_existed_is_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE actions (action_id TEXT PRIMARY KEY, scope TEXT NOT NULL, tool TEXT NOT "
        "NULL, identity TEXT NOT NULL, occurrence INTEGER NOT NULL, state TEXT NOT NULL, "
        "idem_key TEXT, args TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, "
        "first_sent_at REAL, last_sent_at REAL, result TEXT, detail TEXT NOT NULL DEFAULT '', "
        "session TEXT NOT NULL, turn INTEGER NOT NULL, created_at REAL NOT NULL, "
        "updated_at REAL NOT NULL, UNIQUE (scope, identity, occurrence))"
    )
    old.execute(
        "INSERT INTO actions VALUES ('a1', 'default', 'charge', 'i', 1, 'sending', 'a1', "
        "'{\"order_id\": \"9\"}', 1, 0, 0, NULL, '', 's0', 1, 0, 0)"
    )
    old.commit()
    old.close()
    tools = GuardedTools(path, clock=FakeClock())
    sends: list[str] = []

    @tools.guarded(Keyed(identify=("order_id",)))
    def charge(order_id: str, idempotency_key: str) -> dict[str, Any]:
        sends.append(idempotency_key)
        return {}

    tools.recover()  # an action with no owner was left by a process that is gone
    assert [a.state for a in tools.guard.actions()] == [State.DONE]
    assert sends == ["a1"]
    tools.close()
    upgraded = sqlite3.connect(path)
    assert upgraded.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    upgraded.close()


def test_a_new_journal_records_its_format(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "j.db")
    assert journal._version() == SCHEMA_VERSION
    journal.close()
    reopened = Journal(tmp_path / "j.db")  # opening it again changes nothing
    assert reopened._version() == SCHEMA_VERSION
    reopened.close()


def test_a_journal_from_a_newer_nottwice_is_refused_and_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "j.db"
    newer = sqlite3.connect(path)
    newer.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    newer.execute("CREATE TABLE future (x)")
    newer.commit()
    newer.close()
    with pytest.raises(JournalTooNew, match="upgrade NotTwice"):
        Journal(path)
    after = sqlite3.connect(path)
    tables = {row[0] for row in after.execute("SELECT name FROM sqlite_master")}
    after.close()
    assert tables == {"future"}  # nothing was added to it


def test_closing_the_tools_lets_go_of_the_journal(tmp_path: Path) -> None:
    with GuardedTools(tmp_path / "j.db", clock=FakeClock()) as tools:

        @tools.guarded(Keyed(identify=("order_id",)))
        def charge(order_id: str, idempotency_key: str) -> dict[str, Any]:
            return {}

        tools.call("charge", ORDER)
        hold = tools.guard.journal.presence_path
        assert hold is not None
        assert hold.exists()
    assert not hold.exists()
    tools.close()  # a second close does nothing
    with pytest.raises(sqlite3.ProgrammingError):
        tools.call("charge", ORDER)
