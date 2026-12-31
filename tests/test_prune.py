"""Pruning old actions from a journal, and who may read the journal file."""

from __future__ import annotations

import os
import sqlite3
import stat
import sys
from pathlib import Path

import pytest

from nottwice.cli import main
from nottwice.core import Blind, Guard, Journal, Keyed, State

from .fakes import FakeClock, FakeServer

PAY = {"order": "1042", "amount": 10}
SMS = {"customer": "C1", "template": "delay"}


def make_guard(journal: Journal, session: str = "s0") -> tuple[Guard, FakeServer, FakeClock]:
    clock = FakeClock()
    server = FakeServer(clock)
    guard = Guard(
        journal=journal,
        transport=server,
        contracts={
            "pay": Keyed(identify=("order", "amount")),
            "sms": Blind(identify=("customer", "template")),
        },
        clock=clock,
        scope="run1",
        session=session,
    )
    return guard, server, clock


def _count(path: Path, table: str) -> int:
    with sqlite3.connect(path) as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def test_prune_deletes_only_old_settled_actions(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "j.db")
    guard, server, clock = make_guard(journal)
    guard.call("pay", PAY)  # done
    server.outcomes = ["reject"]
    guard.call("pay", {"order": "1", "amount": 1})  # failed
    server.outcomes = ["lost_reply"]
    guard.call("sms", SMS)  # waits for a person
    clock.t = 1000.0
    guard.call("pay", {"order": "2", "amount": 2})  # done, but recent

    assert journal.prune(before=500.0, dry_run=True) == 2
    assert len(guard.actions()) == 4
    assert journal.prune(before=500.0) == 2
    left = {(a.tool, a.state) for a in guard.actions()}
    assert left == {("sms", State.ESCALATED), ("pay", State.DONE)}
    journal.close()
    assert _count(tmp_path / "j.db", "calls") == 2  # their records went with them
    assert _count(tmp_path / "j.db", "shown") == 2


def test_an_action_after_a_pruned_one_gets_a_new_key() -> None:
    journal = Journal()
    guard, server, clock = make_guard(journal)
    first = guard.call("pay", PAY)
    clock.t = 1000.0
    journal.prune(before=500.0)
    second = guard.call("pay", PAY, turn=1)
    assert (second.decision, second.occurrence) == ("new", 2)
    assert second.action_id != first.action_id
    keys = [args["idempotency_key"] for _, args in server.calls]
    assert len(set(keys)) == 2  # the server would have ignored a reused key
    assert len(server.effects) == 2


def test_prune_from_the_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "j.db"
    journal = Journal(path)
    guard, _, _ = make_guard(journal)
    guard.call("pay", PAY)  # at time 0, long ago
    journal.close()
    assert main(["prune", "--older-than", "1", "--dry-run", "--journal", str(path)]) == 0
    assert "would delete 1" in capsys.readouterr().out
    assert main(["prune", "--older-than", "1", "--journal", str(path)]) == 0
    assert "deleted 1" in capsys.readouterr().out
    assert _count(path, "actions") == 0


def test_prune_needs_a_journal_and_a_time(tmp_path: Path) -> None:
    assert main(["prune", "--older-than", "1", "--journal", str(tmp_path / "none.db")]) == 2
    with pytest.raises(SystemExit):
        main(["prune", "--older-than", "0", "--journal", str(tmp_path / "none.db")])
    with pytest.raises(SystemExit):
        main(["prune", "--journal", str(tmp_path / "none.db")])


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permission bits")
def test_only_the_owner_can_read_a_new_journal(tmp_path: Path) -> None:
    path = tmp_path / "j.db"
    journal = Journal(path)
    guard, _, _ = make_guard(journal)
    guard.call("pay", PAY)
    for file in (path, Path(f"{path}-wal"), Path(f"{path}.workers")):
        assert stat.S_IMODE(os.stat(file).st_mode) & 0o077 == 0, file
    journal.close()
