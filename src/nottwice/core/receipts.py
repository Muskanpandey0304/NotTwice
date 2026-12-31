"""Receipts: the short, structured result the model sees after each guarded call."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from .journal import Action
from .states import State

ReceiptStatus = Literal["done", "not_done", "needs_human"]
Decision = Literal["new", "retry", "replay", "rerun"]


@dataclass(frozen=True)
class Receipt:
    status: ReceiptStatus
    action: str
    occurrence: int
    decision: Decision
    note: str
    action_id: str
    result: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "status": self.status,
            "action": self.action,
            "occurrence": self.occurrence,
            "note": self.note,
        }
        if self.result:
            data["result"] = self.result
        return data


@dataclass(frozen=True)
class Alert:
    """An action that has started to wait for a person, for `Guard(on_needs_human=...)`.
    It names the action by its identifying arguments only, so it carries no other argument
    of the call."""

    action_id: str
    action: str  # for example refund(order_id=1042, amount=10)
    why: str
    task: str
    at: float  # seconds since 1970

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "action": self.action,
            "why": self.why,
            "task": self.task,
            "at": self.at,
            "text": (
                f"NotTwice: {self.action} needs a person ({self.why}). Check what happened, "
                f"then: nottwice resolve {self.action_id} --done (or --not-done)"
            ),
        }


@dataclass(frozen=True)
class Report:
    """A task's final status, checked against the journal.

    `claimed` is what the agent said. `status` is what the application should report: it is
    "needs_human" whenever an action's outcome is still unknown, whatever the agent said.
    """

    status: str
    claimed: str
    unresolved: tuple[str, ...] = ()

    @property
    def corrected(self) -> bool:
        return self.status != self.claimed


def status_of(state: State) -> ReceiptStatus:
    if state == State.DONE:
        return "done"
    if state == State.FAILED:
        return "not_done"
    return "needs_human"


_DONE = "Done. Do not call it again unless the task asks for another one."
_UNKNOWN = (
    "The outcome is unknown and cannot be checked safely, so nothing was resent. "
    "A person must check before anyone retries."
)

_NOTES: dict[tuple[Decision, ReceiptStatus], str] = {
    ("new", "done"): _DONE,
    ("new", "needs_human"): _UNKNOWN,
    # One call run again by a framework. The agent never got an answer to it, so it reads
    # like a first answer.
    ("rerun", "done"): _DONE,
    ("rerun", "needs_human"): _UNKNOWN,
    ("retry", "done"): (
        "This repeats your earlier call. That action was carried out once; nothing new was "
        "done. If you want another one, call the tool again."
    ),
    ("retry", "needs_human"): (
        "This repeats your earlier call, whose outcome is still unknown. Nothing was resent. "
        "A person must check before anyone retries."
    ),
    ("replay", "done"): (
        "This action was already carried out before a restart; nothing new was done."
    ),
    ("replay", "needs_human"): (
        "This action was started before a restart and its outcome is unknown. Nothing was "
        "resent. A person must check before anyone retries."
    ),
}


_BUSY = (
    "Another worker is still carrying this out, so nothing was sent. Call again later to "
    "learn how it ended."
)


def make_receipt(action: Action, decision: Decision, label: str, busy: bool = False) -> Receipt:
    """`busy`: another worker that is still running is carrying out the action."""
    status = status_of(action.state)
    if status == "not_done":
        note = f"Not done: {action.detail or 'the request failed'}. Nothing happened."
    elif busy and status == "needs_human":
        note = _BUSY
    else:
        note = _NOTES[(decision, status)]
    return Receipt(
        status=status,
        action=label,
        occurrence=action.occurrence,
        decision=decision,
        note=note,
        action_id=action.action_id,
        result=action.result if status == "done" else None,
    )
