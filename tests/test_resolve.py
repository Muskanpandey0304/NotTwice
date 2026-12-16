"""What a person does about "needs a human": see what is waiting, and record what really
happened."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from nottwice import Blind
from nottwice.adapters.functions import GuardedTools
from nottwice.cli import main
from nottwice.core import State
from nottwice.core.states import InvalidTransition

SMS = {"to": "+4912345", "template": "delay"}


def _tools(journal: Path, sent: list[str], task: str | None = None) -> GuardedTools:
    """A tool whose first call gets no answer, and which cannot be checked."""
    tools = GuardedTools(journal, task=task)

    @tools.guarded(Blind(identify=("to", "template")))
    def send_sms(to: str, template: str) -> None:
        sent.append(to)
        if len(sent) == 1:
            raise TimeoutError

    return tools


def test_what_waits_for_a_person_is_listed_with_the_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    journal = tmp_path / "j.db"
    receipt = _tools(journal, [], task="ticket-7").call("send_sms", SMS)
    assert receipt.status == "needs_human"
    assert main(["unresolved", "--journal", str(journal)]) == 0
    shown = capsys.readouterr().out
    for part in (receipt.action_id, "send_sms(", "+4912345", "ticket-7", "cannot be checked"):
        assert part in shown


def test_any_text_can_be_listed_where_the_output_cannot_encode_it(tmp_path: Path) -> None:
    journal = tmp_path / "j.db"
    _tools(journal, []).call("send_sms", {"to": "नेहा", "template": "₹500 back"})
    listed = subprocess.run(
        [sys.executable, "-m", "nottwice.cli", "unresolved", "--journal", str(journal)],
        capture_output=True,
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},  # a redirected Windows stream
    )
    assert listed.returncode == 0, listed.stderr.decode(errors="replace")
    assert b"send_sms(" in listed.stdout


def test_after_it_did_not_happen_the_next_call_sends_again(tmp_path: Path) -> None:
    journal, sent = tmp_path / "j.db", list[str]()
    tools = _tools(journal, sent)
    action_id = tools.call("send_sms", SMS).action_id
    assert main(["resolve", action_id, "--not-done", "--journal", str(journal)]) == 0
    assert tools.report("done").status == "done"  # nothing is open any more
    again = tools.call("send_sms", SMS)
    assert (again.status, again.decision) == ("done", "new")
    assert len(sent) == 2


def test_after_it_happened_the_agent_is_told_done_and_nothing_is_sent(tmp_path: Path) -> None:
    journal, sent = tmp_path / "j.db", list[str]()
    tools = _tools(journal, sent)
    tools.call("send_sms", SMS)
    [waiting] = tools.unresolved()
    tools.resolve(waiting.action_id, happened=True)
    assert tools.unresolved() == []
    again = tools.call("send_sms", SMS)
    assert (again.status, again.decision) == ("done", "retry")
    assert len(sent) == 1


@pytest.mark.parametrize("answer", ["--done", "--not-done"])
def test_only_what_waits_for_a_person_can_be_resolved(
    tmp_path: Path, answer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    journal = tmp_path / "j.db"
    tools = _tools(journal, ["earlier"])  # so this call succeeds
    done = tools.call("send_sms", SMS)
    assert main(["resolve", done.action_id, answer, "--journal", str(journal)]) == 2
    assert "not waiting for a person" in capsys.readouterr().err
    assert tools.guard.journal.get(done.action_id).state == State.DONE
    assert main(["resolve", "no-such-action", answer, "--journal", str(journal)]) == 2


def test_an_action_still_being_sent_is_left_alone(tmp_path: Path) -> None:
    journal = tmp_path / "j.db"
    tools = GuardedTools(journal)
    seen: list[str] = []

    @tools.guarded(Blind(identify=("to",)))
    def send(to: str) -> None:
        [mine] = tools.unresolved()
        with pytest.raises(InvalidTransition, match="not waiting for a person"):
            tools.guard.resolve_by_person(mine.action_id, happened=True)
        assert main(["resolve", mine.action_id, "--done", "--journal", str(journal)]) == 2
        seen.append(mine.state.value)

    assert tools.call("send", {"to": "a"}).status == "done"
    assert seen == ["sending"]


@pytest.mark.parametrize("command", [["unresolved"], ["resolve", "abc", "--done"]])
def test_a_wrong_journal_path_is_an_error_not_an_empty_journal(
    tmp_path: Path, command: list[str]
) -> None:
    missing = tmp_path / "typo.db"
    assert main([*command, "--journal", str(missing)]) == 2
    assert not missing.exists()
