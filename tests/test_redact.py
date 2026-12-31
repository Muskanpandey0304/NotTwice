"""Redacted arguments: sent as given, never written to the journal."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from nottwice.adapters.contracts_file import contract_from
from nottwice.core import REDACTED, Guard, Journal, Keyed, Lookup, Reply, State
from nottwice.core.contracts import without

from .fakes import Crash, FakeClock, FakeServer

CARD = "4242424242424242"
PAY = {"order": "1042", "amount": 10, "card": CARD}
CONTRACTS = {"pay": Keyed(identify=("order", "amount"), redact=("card",))}


def make_guard(journal: Journal, server: FakeServer | None = None) -> tuple[Guard, FakeServer]:
    clock = server.clock if server else FakeClock()
    server = server or FakeServer(clock)
    guard = Guard(
        journal=journal,
        transport=server,
        contracts=CONTRACTS,
        clock=clock,
        scope="run1",
        session="s0",
    )
    return guard, server


def _crash_while_sending(path: Path) -> FakeServer:
    """A worker that dies during its first send: the payment went through."""
    journal = Journal(path)
    guard, server = make_guard(journal)
    server.outcomes = ["crash"]
    with pytest.raises(Crash):
        guard.call("pay", PAY)
    journal.close()
    return server


def test_a_redacted_argument_is_sent_but_not_kept(tmp_path: Path) -> None:
    path = tmp_path / "j.db"
    journal = Journal(path)
    guard, server = make_guard(journal)
    server.outcomes = ["lost_reply"]  # so it is sent a second time, from memory
    assert guard.call("pay", PAY).status == "done"
    assert [args["card"] for _, args in server.calls] == [CARD, CARD]
    (action,) = guard.actions()
    assert action.args == {"order": "1042", "amount": 10, "card": REDACTED}
    assert guard._hidden == {}  # forgotten once the action is done
    journal.close()
    for name in ("j.db", "j.db-wal"):
        file = tmp_path / name
        assert not file.exists() or CARD.encode() not in file.read_bytes()


def test_after_a_crash_it_goes_to_a_person_instead_of_being_sent_without_it(
    tmp_path: Path,
) -> None:
    server = _crash_while_sending(tmp_path / "j.db")
    guard, _ = make_guard(Journal(tmp_path / "j.db"), server)
    (action,) = guard.recover()
    assert action.state == State.ESCALATED
    assert "redacted" in action.detail
    assert server.sends("pay") == 1


def test_asking_again_after_a_crash_gives_the_values_back(tmp_path: Path) -> None:
    server = _crash_while_sending(tmp_path / "j.db")
    guard, _ = make_guard(Journal(tmp_path / "j.db"), server)
    guard.recover()  # it cannot be sent again from the journal alone: a person is asked
    receipt = guard.call("pay", PAY, turn=1)  # but the agent tries again, with the card
    assert (receipt.decision, receipt.status) == ("retry", "done")
    assert server.calls[-1][1]["card"] == CARD
    assert len(server.effects) == 1  # the same key, so the server did not pay twice


def test_an_argument_that_is_not_given_needs_nothing() -> None:
    guard, server = make_guard(Journal())
    assert guard.call("pay", {"order": "7", "amount": 1}).status == "done"
    assert "card" not in server.calls[0][1]


@pytest.mark.parametrize(
    "make",
    [
        lambda: Keyed(identify=("order", "card"), redact=("card",)),
        lambda: Lookup(
            identify=("order",),
            lookup_tool="find",
            lookup_args=("card",),
            settle_seconds=5,
            redact=("card",),
        ),
    ],
)
def test_what_identifies_or_looks_up_an_action_cannot_be_redacted(make: object) -> None:
    with pytest.raises(ValueError, match="cannot redact"):
        make()  # type: ignore[operator]


def test_a_contracts_file_can_redact() -> None:
    contract = contract_from("pay", {"kind": "keyed", "identify": ["order"], "redact": ["card"]})
    assert contract.redact == ("card",)


# ---- fields of the reply ----------------------------------------------------------------


class _PaysWithAToken:
    """A payment service whose reply holds a secret."""

    def send(self, tool: str, args: Mapping[str, Any]) -> Reply:
        return Reply("ok", {"payment": "p1", "card": {"token": "tok_secret", "brand": "visa"}})


def test_a_redacted_reply_field_is_shown_to_its_caller_but_not_kept(tmp_path: Path) -> None:
    path = tmp_path / "j.db"
    journal = Journal(path)
    contracts = {"pay": Keyed(identify=("order",), redact_result=("card.token", "missing"))}

    def guard(session: str) -> Guard:
        return Guard(
            journal=journal,
            transport=_PaysWithAToken(),
            contracts=contracts,
            clock=FakeClock(),
            scope="run1",
            session=session,
        )

    first = guard("s0").call("pay", {"order": "7"})
    assert first.result == {"payment": "p1", "card": {"token": "tok_secret", "brand": "visa"}}
    replay = guard("s1").call("pay", {"order": "7"})  # answered from the journal
    assert replay.decision == "replay"
    assert replay.result == {"payment": "p1", "card": {"token": REDACTED, "brand": "visa"}}
    journal.close()
    for name in ("j.db", "j.db-wal"):
        file = tmp_path / name
        assert not file.exists() or b"tok_secret" not in file.read_bytes()


def test_without_hides_names_and_paths() -> None:
    data = {"a": 1, "b.c": 2, "d": {"e": 3, "f": 4}, "g": "text"}
    assert without(data, ["a", "b.c", "d.e", "g.h", "x.y"]) == {
        "a": REDACTED,
        "b.c": REDACTED,
        "d": {"e": REDACTED, "f": 4},
        "g": "text",
    }
    assert data["d"] == {"e": 3, "f": 4}  # the original is left as it was
