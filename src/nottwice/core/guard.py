"""The guard: sits between an agent and its tools so each intended action happens once.

For every call to a guarded tool the guard:

1. Works out the action's identity from the contract's identifying fields.
2. Decides whether the call is a new action or a retry of an earlier one (the occurrence
   rule, below).
3. For a new action, commits it to the journal as SENDING, then sends it.
4. If the outcome is unknown, settles it as the contract allows: retry with the same key,
   wait and look it up, or escalate to a person. It never resends after a lookup that
   found nothing unless the contract says that is safe.
5. Returns a receipt saying done, not_done or needs_human.

The occurrence rule ("scoped" identity): a call is a retry of an earlier matching action
only if this agent session has not yet been shown that action as done. A matching action
that was shown as done means the new call is deliberate, so it becomes a new occurrence.
Two matching calls in the same model turn are always two occurrences.

Actions from an earlier session depend on what the scope stands for. If it is one task
(`scope_is_one_task`, the default), that session is the same task before a crash and
restart, and its actions are replayed in order. If unrelated runs share the scope, only
actions whose result never reached a caller are replayed: one that an earlier run was told
was done is finished, and asking for it again is a new request.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from .contracts import Blind, Contract, Keyed, Lookup, Natural
from .identity import action_id_of, canonical_value, describe, identity_of
from .journal import Action, Journal
from .receipts import Decision, Receipt, Report, make_receipt
from .states import UNFINISHED, State

IdentityMode = Literal["scoped", "content", "model_key"]
EventHook = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True)
class Reply:
    """What a transport returns. `rejected` means definitely not done."""

    status: Literal["ok", "rejected", "timeout", "error"]
    payload: dict[str, Any] = field(default_factory=dict)
    detail: str = ""


class Transport(Protocol):
    def send(self, tool: str, args: Mapping[str, Any]) -> Reply: ...


class Clock(Protocol):
    def now(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    """Real time, for use outside the lab."""

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))


def _ignore(kind: str, data: dict[str, Any]) -> None:
    return None


class Guard:
    def __init__(
        self,
        *,
        journal: Journal,
        transport: Transport,
        contracts: Mapping[str, Contract],
        clock: Clock,
        scope: str,
        session: str,
        identity_mode: IdentityMode = "scoped",
        scope_is_one_task: bool = True,
        model_key_param: str = "request_id",
        on_event: EventHook = _ignore,
    ) -> None:
        self.journal = journal
        self.transport = transport
        self.contracts = contracts  # kept by reference, so tools registered later are seen
        self.clock = clock
        self.scope = scope
        self.session = session
        self.identity_mode = identity_mode
        self.scope_is_one_task = scope_is_one_task
        self.model_key_param = model_key_param
        self.on_event = on_event
        self._unkeyed_calls = 0

    def guards(self, tool: str) -> bool:
        return tool in self.contracts

    # ---- public API ----------------------------------------------------------------------

    def call(self, tool: str, args: Mapping[str, Any], turn: int = 0) -> Receipt:
        contract = self.contracts[tool]
        args = dict(args)
        model_key = None
        if self.identity_mode == "model_key":  # the model names its actions in this argument
            model_key = args.pop(self.model_key_param, None)
        # The guard, not the caller, owns keys, references and deadlines.
        if isinstance(contract, Keyed):
            args.pop(contract.key_param, None)
        if isinstance(contract, Lookup):
            for name in (contract.ref_param, contract.expiry_param):
                if name:
                    args.pop(name, None)
        identity = self._identity(tool, args, contract, model_key)
        label = describe(tool, args, contract.identify)

        target, decision = self._match(identity, turn)
        if target is None:
            action, created = self._create(tool, identity, args, contract, turn)
            decision = "new" if created else self._kind(action)
            self._emit_decision(action, decision, turn)
            if created:
                self.on_event(
                    "guard.state",
                    {"action_id": action.action_id, "from": None, "to": "sending", "attempt": 1},
                )
                action = self._dispatch(action, contract)
        else:
            action = target
            self._emit_decision(action, decision, turn)
            if action.state == State.ESCALATED and isinstance(contract, Keyed | Natural):
                # Resending is always safe here, so a repeated call earns a fresh try.
                budget_start = action.attempts
                action = self._resend(action, contract)
                action = self._resolve(action, contract, budget_start)
        if action.state in UNFINISHED:
            action = self._resolve(action, contract)

        now = self.clock.now()
        self.journal.record_call(
            scope=self.scope,
            session=self.session,
            turn=turn,
            tool=tool,
            action_id=action.action_id,
            decision=decision,
            now=now,
        )
        receipt = make_receipt(action, decision, label)
        self.journal.mark_shown(self.session, action.action_id, receipt.status, now)
        return receipt

    def recover(self) -> list[Action]:
        """Settle every action an interrupted run left unfinished. Call before acting again."""
        settled = []
        for action in self.journal.unfinished(self.scope):
            if action.state != State.UNKNOWN:
                action = self._move(action, State.UNKNOWN, detail="interrupted by a crash")
            contract = self.contracts.get(action.tool)
            if contract is None:
                settled.append(self._move(action, State.ESCALATED, detail="no contract"))
                continue
            settled.append(self._resolve(action, contract))
        self.on_event("guard.recovered", {"actions": [a.action_id for a in settled]})
        return settled

    def receipt_lost(self, receipt: Receipt) -> None:
        """Say that the caller never got this receipt, for example because it stopped
        waiting. The action stays as it is, and asking for it again counts as a retry."""
        self.journal.forget_shown(self.session, receipt.action_id)
        self.on_event("guard.receipt_lost", {"action_id": receipt.action_id})

    def resolve_by_person(self, action_id: str, happened: bool) -> Action:
        """Record a person's answer for an escalated action."""
        action = self.journal.get(action_id)
        new = State.DONE if happened else State.FAILED
        return self._move(action, new, detail="confirmed by a person")

    def actions(self) -> list[Action]:
        return self.journal.all(self.scope)

    def unresolved(self) -> list[Action]:
        """Actions whose outcome is not known: a person has to look at them."""
        return [a for a in self.actions() if a.state not in (State.DONE, State.FAILED)]

    def check_report(self, claimed: str) -> Report:
        """Check the agent's final status against the journal. A model can say "done"
        although a receipt said needs_human, so the application should report this status
        and not the model's. Covers the whole scope: use one scope per task."""
        labels = []
        for action in self.unresolved():
            contract = self.contracts.get(action.tool)
            identify = contract.identify if contract else tuple(action.args)
            labels.append(describe(action.tool, action.args, identify))
        status = "needs_human" if labels else claimed
        report = Report(status, claimed, tuple(labels))
        self.on_event(
            "guard.report",
            {"claimed": claimed, "status": status, "unresolved": list(report.unresolved)},
        )
        return report

    # ---- identity and matching ------------------------------------------------------------

    def _identity(
        self, tool: str, args: Mapping[str, Any], contract: Contract, model_key: Any
    ) -> str:
        if self.identity_mode != "model_key":
            return identity_of(
                tool,
                args,
                contract.identify,
                numbers=contract.numbers,
                ignore_case=contract.ignore_case,
            )
        if model_key is not None and str(model_key).strip():
            return identity_of(tool, {"request_id": model_key}, ["request_id"])
        self._unkeyed_calls += 1
        unique = f"{self.session}/{self._unkeyed_calls}"
        return identity_of(tool, {"unkeyed_call": unique}, ["unkeyed_call"])

    def _match(self, identity: str, turn: int) -> tuple[Action | None, Decision]:
        live = [a for a in self.journal.find(self.scope, identity) if a.state != State.FAILED]
        if self.identity_mode != "scoped":
            return (live[0], self._kind(live[0])) if live else (None, "new")
        for action in live:
            if action.session == self.session and action.turn == turn:
                continue  # same model turn: never a retry
            if self.journal.shown_status(self.session, action.action_id) == "done":
                continue  # this session knows it happened, so a new call is deliberate
            if (
                not self.scope_is_one_task
                and action.session != self.session
                and self.journal.delivered_done(action.action_id)
            ):
                continue  # an earlier, unrelated run knew it happened: this is a new request
            return action, self._kind(action)
        return None, "new"

    def _kind(self, action: Action) -> Decision:
        return "retry" if action.session == self.session else "replay"

    def _create(
        self, tool: str, identity: str, args: dict[str, Any], contract: Contract, turn: int
    ) -> tuple[Action, bool]:
        """Commit a new occurrence as SENDING. Returns (action, created by this call)."""
        existing = self.journal.find(self.scope, identity)
        occurrence = max((a.occurrence for a in existing), default=0) + 1
        action_id = action_id_of(self.scope, identity, occurrence)
        try:
            action = self.journal.create(
                action_id=action_id,
                scope=self.scope,
                tool=tool,
                identity=identity,
                occurrence=occurrence,
                idem_key=action_id if isinstance(contract, Keyed) else None,
                args=args,
                session=self.session,
                turn=turn,
                now=self.clock.now(),
            )
        except sqlite3.IntegrityError:
            # Another worker created this occurrence first: use theirs, never send twice.
            return self.journal.get(action_id), False
        return action, True

    def _emit_decision(self, action: Action, decision: Decision, turn: int) -> None:
        self.on_event(
            "guard.decision",
            {
                "tool": action.tool,
                "action_id": action.action_id,
                "occurrence": action.occurrence,
                "decision": decision,
                "turn": turn,
                "state": action.state.value,
            },
        )

    # ---- sending and settling -------------------------------------------------------------

    def _move(
        self,
        action: Action,
        new: State,
        *,
        detail: str | None = None,
        result: dict[str, Any] | None = None,
        sent: bool = False,
    ) -> Action:
        moved = self.journal.transition(
            action.action_id, new, now=self.clock.now(), detail=detail, result=result, sent=sent
        )
        self.on_event(
            "guard.state",
            {
                "action_id": action.action_id,
                "from": action.state.value,
                "to": new.value,
                "detail": detail or "",
                "attempt": moved.attempts,
            },
        )
        return moved

    def _dispatch(self, action: Action, contract: Contract) -> Action:
        """Send an action already committed as SENDING, and record the result."""
        args = dict(action.args)
        if isinstance(contract, Keyed) and action.idem_key:
            args[contract.key_param] = action.idem_key
        if isinstance(contract, Lookup):
            if contract.ref_param:
                args[contract.ref_param] = action.action_id
            if contract.expiry_param:
                sent = action.last_sent_at
                sent = self.clock.now() if sent is None else sent
                args[contract.expiry_param] = sent + contract.expires_after
        reply = self.transport.send(action.tool, args)
        if reply.status == "ok":
            return self._move(action, State.DONE, result=reply.payload, detail="")
        if reply.status == "rejected":
            return self._move(action, State.FAILED, detail=reply.detail or "rejected")
        return self._move(action, State.UNKNOWN, detail=f"{reply.status}: {reply.detail}")

    def _resend(self, action: Action, contract: Contract) -> Action:
        action = self._move(action, State.SENDING, sent=True, detail="retry")
        return self._dispatch(action, contract)

    def _resolve(self, action: Action, contract: Contract, budget_start: int = 0) -> Action:
        """Settle an UNKNOWN action as its contract allows. Keyed and Natural actions get
        max_attempts sends counted from budget_start."""
        while action.state == State.UNKNOWN:
            if isinstance(contract, Keyed | Natural):
                used = action.attempts - budget_start
                if used >= contract.max_attempts:
                    return self._move(action, State.ESCALATED, detail="retries used up")
                self.clock.sleep(contract.backoff_seconds * 2 ** max(0, used - 1))
                action = self._resend(action, contract)
            elif isinstance(contract, Lookup):
                action = self._move(action, State.CHECKING)
                found, item = self._check(action, contract)
                if found == "error":
                    return self._move(action, State.ESCALATED, detail="lookup failed")
                if found == "unsure":
                    return self._move(
                        action,
                        State.ESCALATED,
                        detail="the lookup cannot tell whether this is the action asked for",
                    )
                if found == "stale":
                    return self._move(
                        action,
                        State.ESCALATED,
                        detail="the lookup cannot show that it is up to date",
                    )
                if found == "found":
                    action = self._move(action, State.DONE, result=item, detail="found by lookup")
                elif not contract.may_resend:
                    return self._move(
                        action,
                        State.ESCALATED,
                        detail="not found, but the request may still arrive",
                    )
                elif action.attempts < contract.max_attempts:
                    action = self._resend(action, contract)
                else:
                    return self._move(
                        action, State.FAILED, detail="not found after the settle time"
                    )
            elif isinstance(contract, Blind):
                return self._move(
                    action, State.ESCALATED, detail="outcome unknown and the tool cannot be checked"
                )
        return action

    def _check(
        self, action: Action, contract: Lookup
    ) -> tuple[Literal["found", "absent", "unsure", "stale", "error"], dict[str, Any]]:
        """Look the action up once the settle time has passed. "absent" means not found in an
        answer that may be trusted; "unsure" that the answer cannot tell; "stale" that no
        answer was recent enough."""
        now = self.clock.now()
        sent = action.last_sent_at if action.last_sent_at is not None else now
        due = sent + contract.settle_seconds
        if due > now:
            self.clock.sleep(due - now)
        # The last moment the request could have taken effect.
        ran_by = contract.expires_after if contract.expiry_param else contract.settle_seconds
        cutoff = sent + ran_by + contract.clock_skew_seconds
        lookup_args = {name: action.args.get(name) for name in contract.lookup_args}
        behind = 0.0
        for look in range(contract.max_looks):
            if look:
                self.clock.sleep(min(behind + 1.0, contract.settle_seconds))
            reply = self.transport.send(contract.lookup_tool, lookup_args)
            if reply.status != "ok":
                return "error", {}
            found, item = self._find(action, contract, reply.payload)
            if found == "found" or contract.as_of_field is None:
                return found, item
            as_of = reply.payload.get(contract.as_of_field)
            if not isinstance(as_of, int | float):
                break
            behind = cutoff - as_of
            if behind <= 0:
                return found, item
        return "stale", {}

    def _find(
        self, action: Action, contract: Lookup, payload: Mapping[str, Any]
    ) -> tuple[Literal["found", "absent", "unsure"], dict[str, Any]]:
        since = (action.first_sent_at or 0.0) - contract.clock_skew_seconds
        items = payload.get("items", [])
        unsure = False  # an item that might be ours: then "not found" would prove nothing
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            if contract.ref_param and item.get(contract.ref_param) == action.action_id:
                return "found", item
            likeness = _likeness(item, action.args, contract)
            stamp = item.get(contract.time_field)
            if not (likeness and isinstance(stamp, int | float) and stamp >= since):
                continue
            if contract.ref_param is None:
                if likeness == "same":
                    return "found", item
                unsure = True
            # A matching item with no reference field at all means the service does not
            # return references, so not finding ours would prove nothing.
            elif contract.ref_param not in item:
                unsure = True
        return ("unsure" if unsure else "absent"), {}


def _likeness(
    item: Mapping[str, Any], args: Mapping[str, Any], contract: Lookup
) -> Literal["same", "similar", None]:
    """How a lookup item compares with what was asked for. A service may hand a number back
    as text, so those still count as the same. Values that are alike only when capitals and
    number formats are ignored are "similar": maybe ours, maybe another action."""
    likeness: Literal["same", "similar"] = "same"
    for name in contract.identify:
        theirs, ours = item.get(name), args.get(name)
        as_number = name in contract.numbers or _is_number(theirs) or _is_number(ours)
        ignore_case = name in contract.ignore_case
        if canonical_value(theirs, as_number=as_number, ignore_case=ignore_case) != (
            canonical_value(ours, as_number=as_number, ignore_case=ignore_case)
        ):
            likeness = "similar"
            if canonical_value(theirs, as_number=True, ignore_case=True) != (
                canonical_value(ours, as_number=True, ignore_case=True)
            ):
                return None
    return likeness


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)
