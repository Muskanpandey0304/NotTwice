"""Action states and the transitions the journal allows."""

from __future__ import annotations

from enum import StrEnum


class State(StrEnum):
    SENDING = "sending"
    DONE = "done"
    FAILED = "failed"
    UNKNOWN = "unknown"
    CHECKING = "checking"
    ESCALATED = "escalated"


ALLOWED: dict[State, frozenset[State]] = {
    State.SENDING: frozenset({State.DONE, State.FAILED, State.UNKNOWN}),
    State.UNKNOWN: frozenset({State.SENDING, State.CHECKING, State.ESCALATED}),
    State.CHECKING: frozenset(
        {State.DONE, State.FAILED, State.SENDING, State.UNKNOWN, State.ESCALATED}
    ),
    # ESCALATED -> SENDING only for contracts where resending is always safe (Keyed, Natural).
    State.ESCALATED: frozenset({State.DONE, State.FAILED, State.SENDING}),
    State.DONE: frozenset(),
    State.FAILED: frozenset(),
}

# States in which the guard has nothing more to do on its own.
SETTLED = frozenset({State.DONE, State.FAILED, State.ESCALATED})
# States an interrupted run can leave behind; recovery settles them first.
UNFINISHED = frozenset({State.SENDING, State.CHECKING, State.UNKNOWN})


class InvalidTransition(Exception):
    pass


def check_transition(old: State, new: State) -> None:
    if new not in ALLOWED[old]:
        raise InvalidTransition(f"{old} -> {new} is not allowed")
