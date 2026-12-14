"""The guard's behaviour per contract, the occurrence rule, and crash recovery."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Literal

import pytest

from nottwice.core import Blind, Guard, IdentityMode, Journal, Keyed, Lookup, Natural, State
from nottwice.core.contracts import Contract
from nottwice.core.states import InvalidTransition

from .fakes import Crash, FakeClock, FakeServer

TICKET_CONTRACT = Lookup(
    identify=("customer", "category"),
    lookup_tool="find",
    lookup_args=("customer",),
    settle_seconds=30.0,
)
CONTRACTS: dict[str, Contract] = {
    "pay": Keyed(identify=("order", "amount")),
    "ticket": replace(TICKET_CONTRACT, on_not_found="resend"),
    "sms": Blind(identify=("customer", "template")),
    "address": Natural(identify=("order", "address")),
}
PAY = {"order": "1042", "amount": 10}
TICKET = {"customer": "C1", "category": "damaged", "subject": "Broken"}
SMS = {"customer": "C1", "template": "delay"}


def make_guard(
    journal: Journal | None = None,
    session: str = "s0",
    mode: IdentityMode = "scoped",
    server: FakeServer | None = None,
    clock: FakeClock | None = None,
    on_not_found: Literal["ask", "resend"] = "resend",
    one_task: bool = True,
) -> tuple[Guard, FakeServer, FakeClock]:
    clock = clock or FakeClock()
    server = server or FakeServer(clock)
    guard = Guard(
        journal=journal or Journal(),
        transport=server,
        contracts={**CONTRACTS, "ticket": replace(TICKET_CONTRACT, on_not_found=on_not_found)},
        clock=clock,
        scope="run1",
        session=session,
        identity_mode=mode,
        scope_is_one_task=one_task,
    )
    return guard, server, clock


# ---- contracts ---------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["lost_reply", "lost_request", "error"])
def test_keyed_retries_with_the_same_key(outcome: str) -> None:
    guard, server, _ = make_guard()
    server.outcomes = [outcome]
    receipt = guard.call("pay", PAY)
    assert receipt.status == "done"
    assert len(server.effects) == 1
    keys = {args["idempotency_key"] for _, args in server.calls}
    assert len(keys) == 1


def test_keyed_ignores_a_key_from_the_caller() -> None:
    guard, server, _ = make_guard()
    guard.call("pay", {**PAY, "idempotency_key": "chosen-by-model"})
    assert server.calls[0][1]["idempotency_key"] != "chosen-by-model"


def test_keyed_escalates_when_retries_are_used_up() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_request"] * 10
    receipt = guard.call("pay", PAY)
    assert receipt.status == "needs_human"
    assert server.sends("pay") == Keyed(identify=()).max_attempts


def test_lookup_finds_the_effect_after_the_settle_time() -> None:
    guard, server, clock = make_guard()
    server.outcomes = ["lost_reply"]
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "done"
    assert server.sends("ticket") == 1
    assert len(server.effects) == 1
    assert clock.now() >= 30.0


def test_lookup_asks_a_person_by_default_when_nothing_is_found() -> None:
    guard, server, _ = make_guard(on_not_found="ask")
    server.outcomes = ["lost_request"]
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "needs_human"
    assert server.sends("ticket") == 1
    assert guard.call("ticket", TICKET, turn=1).status == "needs_human"  # no new send
    assert server.sends("ticket") == 1


@pytest.mark.parametrize("claimed", ["done", "not_done", "needs_human"])
def test_the_report_says_needs_human_while_an_action_is_unresolved(claimed: str) -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["ok", "lost_reply"]
    guard.call("pay", PAY)
    guard.call("sms", SMS, turn=1)
    report = guard.check_report(claimed)
    assert report.status == "needs_human"
    assert report.corrected == (claimed != "needs_human")
    assert report.unresolved == ("sms(customer=C1, template=delay)",)


def test_the_report_keeps_the_claim_when_everything_is_settled() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_reply"]
    receipt = guard.call("sms", SMS)
    guard.resolve_by_person(receipt.action_id, happened=True)
    report = guard.check_report("done")
    assert report.status == "done"
    assert not report.corrected
    assert report.unresolved == ()


def test_lookup_resends_when_the_contract_allows_it() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_request"]
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "done"
    assert server.sends("ticket") == 2
    assert len(server.effects) == 1


def test_lookup_ignores_matching_items_older_than_the_action() -> None:
    guard, server, clock = make_guard()
    guard.call("ticket", TICKET)  # occurrence 1, shown as done
    clock.sleep(100)
    server.outcomes = ["lost_request"]
    receipt = guard.call("ticket", TICKET)  # a deliberate second ticket
    assert receipt.status == "done"
    assert receipt.occurrence == 2
    assert len(server.effects) == 2  # the old ticket did not count as this one


def test_blind_escalates_and_never_resends() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_reply"]
    receipt = guard.call("sms", SMS)
    assert receipt.status == "needs_human"
    assert server.sends("sms") == 1


def test_natural_retries() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["error"]
    receipt = guard.call("address", {"order": "1", "address": "Main St"})
    assert receipt.status == "done"
    assert server.sends("address") == 2


def test_rejection_is_not_done_and_a_new_call_is_a_new_attempt() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["reject"]
    first = guard.call("pay", PAY)
    assert first.status == "not_done"
    second = guard.call("pay", PAY, turn=1)
    assert second.status == "done"
    assert second.occurrence == 2
    assert server.calls[0][1]["idempotency_key"] != server.calls[1][1]["idempotency_key"]


# ---- the occurrence rule -----------------------------------------------------------------


def test_a_repeat_after_done_is_a_new_occurrence() -> None:
    guard, server, _ = make_guard()
    assert guard.call("pay", PAY, turn=0).occurrence == 1
    second = guard.call("pay", PAY, turn=1)
    assert (second.decision, second.occurrence) == ("new", 2)
    assert len(server.effects) == 2


def test_a_repeat_after_needs_human_is_a_retry_and_sends_nothing() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_reply"]
    guard.call("sms", SMS, turn=0)
    again = guard.call("sms", SMS, turn=1)
    assert (again.decision, again.status) == ("retry", "needs_human")
    assert server.sends("sms") == 1


def test_two_calls_in_one_turn_are_two_occurrences() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_reply", "ok"]
    guard.call("sms", SMS, turn=3)
    second = guard.call("sms", SMS, turn=3)
    assert (second.decision, second.occurrence) == ("new", 2)
    assert server.sends("sms") == 2


def test_rewording_free_text_does_not_change_identity() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_reply"]
    guard.call("sms", SMS, turn=0)
    again = guard.call("sms", {**SMS, "customer": " C1 "}, turn=1)
    assert again.decision == "retry"


def test_content_mode_blocks_intended_repeats() -> None:
    guard, server, _ = make_guard(mode="content")
    guard.call("pay", PAY, turn=0)
    second = guard.call("pay", PAY, turn=1)
    assert second.decision == "retry"
    assert len(server.effects) == 1


def test_model_key_mode_follows_the_model_key() -> None:
    guard, server, _ = make_guard(mode="model_key")
    guard.call("pay", {**PAY, "request_id": "a"}, turn=0)
    guard.call("pay", {**PAY, "request_id": "a"}, turn=1)
    guard.call("pay", {**PAY, "request_id": "b"}, turn=2)
    guard.call("pay", PAY, turn=3)
    guard.call("pay", PAY, turn=4)
    assert len(server.effects) == 4
    assert all("request_id" not in args for _, args in server.calls)


def test_a_new_session_replays_earlier_actions_in_order() -> None:
    journal = Journal()
    first, server, clock = make_guard(journal=journal, session="s0")
    first.call("pay", PAY, turn=0)
    first.call("pay", PAY, turn=1)
    second, _, _ = make_guard(journal=journal, session="s1", server=server, clock=clock)
    replays = [second.call("pay", PAY, turn=t) for t in range(3)]
    assert [r.decision for r in replays] == ["replay", "replay", "new"]
    assert [r.occurrence for r in replays] == [1, 2, 3]
    assert len(server.effects) == 3


def test_unrelated_runs_do_not_replay_what_an_earlier_run_was_told() -> None:
    journal = Journal()
    first, server, clock = make_guard(journal=journal, session="s0", one_task=False)
    first.call("pay", PAY)
    second, _, _ = make_guard(
        journal=journal, session="s1", server=server, clock=clock, one_task=False
    )
    receipt = second.call("pay", PAY)
    assert (receipt.decision, receipt.occurrence) == ("new", 2)
    assert len(server.effects) == 2


def test_an_unrelated_run_still_waits_for_an_outcome_nobody_knows() -> None:
    journal = Journal()
    first, server, clock = make_guard(journal=journal, session="s0", one_task=False)
    server.outcomes = ["lost_reply"]
    assert first.call("sms", SMS).status == "needs_human"
    second, _, _ = make_guard(
        journal=journal, session="s1", server=server, clock=clock, one_task=False
    )
    receipt = second.call("sms", SMS)
    assert (receipt.decision, receipt.status) == ("replay", "needs_human")
    assert server.sends("sms") == 1


def test_a_within_run_retry_is_not_confused_by_another_runs_receipt() -> None:
    journal = Journal()
    first, server, clock = make_guard(journal=journal, session="s0", one_task=False)
    receipt = first.call("pay", PAY)
    first.receipt_lost(receipt)
    second, _, _ = make_guard(
        journal=journal, session="s1", server=server, clock=clock, one_task=False
    )
    assert second.call("pay", PAY).decision == "replay"  # nobody had been told, until now
    assert first.call("pay", PAY, turn=1).decision == "retry"  # its own unanswered call
    assert len(server.effects) == 1


# ---- crashes and the journal -------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "args", "expected"),
    [("pay", PAY, State.DONE), ("ticket", TICKET, State.DONE), ("sms", SMS, State.ESCALATED)],
)
def test_recovery_settles_an_interrupted_action(
    tool: str, args: dict[str, object], expected: State, tmp_path: Path
) -> None:
    path = tmp_path / "journal.db"
    first, server, clock = make_guard(journal=Journal(path), session="s0")
    server.outcomes = ["crash"]
    with pytest.raises(Crash):
        first.call(tool, args)
    second, _, _ = make_guard(journal=Journal(path), session="s1", server=server, clock=clock)
    settled = second.recover()
    assert [a.state for a in settled] == [expected]
    assert len(server.effects) == 1
    receipt = second.call(tool, args)
    assert receipt.decision == "replay"
    assert len(server.effects) == 1


def test_the_journal_survives_reopening(tmp_path: Path) -> None:
    path = tmp_path / "journal.db"
    guard, _, _ = make_guard(journal=Journal(path))
    guard.call("pay", PAY)
    reopened = Journal(path)
    actions = reopened.all("run1")
    assert [(a.tool, a.state) for a in actions] == [("pay", State.DONE)]


def test_the_journal_refuses_a_duplicate_action_and_bad_transitions() -> None:
    guard, _, _ = make_guard()
    guard.call("pay", PAY)
    action = guard.actions()[0]
    with pytest.raises(sqlite3.IntegrityError):
        guard.journal.create(
            action_id="other",
            scope=action.scope,
            tool=action.tool,
            identity=action.identity,
            occurrence=action.occurrence,
            idem_key=None,
            args={},
            session="s0",
            turn=0,
            now=0.0,
        )
    with pytest.raises(InvalidTransition):
        guard.journal.transition(action.action_id, State.SENDING, now=1.0)


def test_a_person_can_settle_an_escalated_action() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_reply"]
    receipt = guard.call("sms", SMS)
    settled = guard.resolve_by_person(receipt.action_id, happened=True)
    assert settled.state == State.DONE


# ---- expiry and reference: making "not found" proof ----------------------------------------

EXPIRY_TICKET = replace(
    TICKET_CONTRACT, ref_param="ref", expiry_param="valid_until", expires_after=10.0
)


def expiry_guard(contract: Lookup = EXPIRY_TICKET) -> tuple[Guard, FakeServer, FakeClock]:
    clock = FakeClock()
    server = FakeServer(clock)
    guard = Guard(
        journal=Journal(),
        transport=server,
        contracts={"ticket": contract},
        clock=clock,
        scope="run1",
        session="s0",
    )
    return guard, server, clock


def test_with_an_expiry_a_lost_request_is_sent_again() -> None:
    guard, server, _ = expiry_guard()
    server.outcomes = ["lost_request"]
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "done"
    assert server.sends("ticket") == 2
    assert len(server.effects) == 1


def test_the_guard_sends_its_reference_and_a_fresh_deadline_each_time() -> None:
    guard, server, _ = expiry_guard()
    server.outcomes = ["lost_request"]
    receipt = guard.call("ticket", {**TICKET, "ref": "from-model", "valid_until": 1e12})
    first, second = [args for tool, args in server.calls if tool == "ticket"]
    assert first["ref"] == second["ref"] == receipt.action_id
    assert first["valid_until"] == 10.0
    assert second["valid_until"] > first["valid_until"] + 30.0


def test_another_ticket_like_ours_is_not_taken_for_ours() -> None:
    guard, server, _ = expiry_guard()
    server.outcomes = ["lost_request"]
    server.effects.append({**TICKET, "ref": "someone-else", "created_at": 1.0})
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "done"
    assert server.sends("ticket") == 2


def test_a_service_that_returns_no_reference_is_not_trusted() -> None:
    guard, server, _ = expiry_guard()
    server.outcomes = ["lost_request"]
    server.effects.append({**TICKET, "created_at": 1.0})  # no "ref" field at all
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "needs_human"
    assert server.sends("ticket") == 1


@pytest.mark.parametrize("expires_after", [0.0, 30.0, 31.0])
def test_the_expiry_must_fall_before_the_lookup(expires_after: float) -> None:
    with pytest.raises(ValueError, match="expires_after"):
        replace(TICKET_CONTRACT, expiry_param="valid_until", expires_after=expires_after)


# ---- values that only look alike ------------------------------------------------------------


def test_a_similar_lookup_item_is_neither_ours_nor_proof_that_ours_is_missing() -> None:
    guard, server, _ = make_guard()
    server.outcomes = ["lost_request"]
    server.effects.append({**TICKET, "customer": "c1", "created_at": 1.0})
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "needs_human"  # not "done", and not resent either
    assert server.sends("ticket") == 1


def test_a_contract_may_ignore_capitals_in_a_field() -> None:
    guard, server, _ = expiry_guard(replace(TICKET_CONTRACT, ignore_case=("customer",)))
    server.outcomes = ["lost_request"]
    server.effects.append({**TICKET, "customer": "c1", "created_at": 1.0})
    assert guard.call("ticket", TICKET).status == "done"


def test_a_lookup_may_write_a_number_as_text() -> None:
    contract = Lookup(("order", "amount"), "find", ("order",), settle_seconds=30.0)
    guard, server, _ = expiry_guard(contract)
    server.outcomes = ["lost_request"]
    server.effects.append({"order": "1042", "amount": "10.00", "created_at": 1.0})
    assert guard.call("ticket", PAY).status == "done"
    assert server.sends("ticket") == 1


# ---- freshness: an empty answer counts only if it is recent enough ---------------------------

FRESH_TICKET = replace(EXPIRY_TICKET, as_of_field="as_of")


def test_a_stale_lookup_is_trusted_without_a_freshness_field_and_duplicates() -> None:
    guard, server, _ = expiry_guard()
    server.lag = 60.0  # longer than the settle time
    server.outcomes = ["lost_reply"]
    guard.call("ticket", TICKET)
    assert len(server.effects) == 2


def test_a_stale_lookup_is_read_again_before_anything_is_resent() -> None:
    guard, server, _ = expiry_guard(FRESH_TICKET)
    server.lag = 60.0
    server.outcomes = ["lost_reply"]
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "done"
    assert len(server.effects) == 1
    assert server.sends("find") == 2


def test_a_lookup_that_never_catches_up_goes_to_a_person() -> None:
    guard, server, _ = expiry_guard(FRESH_TICKET)
    server.lag = 1_000_000.0
    server.outcomes = ["lost_request"]
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "needs_human"
    assert server.sends("ticket") == 1
    assert server.sends("find") == FRESH_TICKET.max_looks


def test_a_recent_empty_lookup_is_resent_at_once() -> None:
    guard, server, _ = expiry_guard(FRESH_TICKET)
    server.outcomes = ["lost_request"]
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "done"
    assert server.sends("ticket") == 2
    assert server.sends("find") == 1


def test_a_lookup_that_does_not_say_how_recent_it_is_goes_to_a_person() -> None:
    guard, server, _ = expiry_guard(FRESH_TICKET)
    server.reports_as_of = False
    server.outcomes = ["lost_request"]
    receipt = guard.call("ticket", TICKET)
    assert receipt.status == "needs_human"
    assert server.sends("ticket") == 1
