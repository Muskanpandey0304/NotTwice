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

A caller with its own ID for each tool call can pass it as `call_id`. A framework that runs a
step again (after a pause, a retry or a crash) passes the same ID, and the guard then answers
from what that call already did, whatever the occurrence rule says.
"""

from __future__ import annotations

import itertools
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

from .contracts import REDACTED, Blind, Contract, Keyed, Lookup, Natural, without
from .identity import action_id_of, describe, identity_of
from .journal import Action, Busy, Journal
from .lookup import Answer, at, moment, read_reply
from .receipts import Alert, Decision, Receipt, Report, make_receipt
from .states import UNFINISHED, State
from .values import record_args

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


class Caller:
    """The caller of one guarded call, for as long as it waits for the receipt.

    Pass one to `Guard.call`, and call `give_up` when the caller stops waiting. The guard
    counts the receipt as shown only if the caller still waits at the end of the call, in the
    action's turn; one counted just before the caller gave up is taken back by `give_up`. A
    retry made after `give_up` therefore always counts as a retry, not as a new request.

    `still_waiting` is asked too, for a caller that can also tell from the call's own thread
    that it has gone (the MCP proxy learns this from MCP's cancellation notice)."""

    def __init__(self, still_waiting: Callable[[], bool] | None = None) -> None:
        self._still_waiting = still_waiting
        self._lock = threading.Lock()
        self._gone = False
        self._shown: tuple[Guard, Receipt] | None = None

    def deliver(self, guard: Guard, receipt: Receipt, now: float) -> bool:
        """Count the receipt as shown, unless the caller has gone. For the guard."""
        with self._lock:
            if self._gone or (self._still_waiting is not None and not self._still_waiting()):
                return False
            guard.journal.mark_shown(guard.session, receipt.action_id, receipt.status, now)
            self._shown = (guard, receipt)
            return True

    def give_up(self) -> None:
        """The caller stopped waiting: a receipt already counted as shown is taken back."""
        with self._lock:
            self._gone = True
            shown, self._shown = self._shown, None
        if shown is not None:
            guard, receipt = shown
            guard.receipt_lost(receipt)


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
        on_event: EventHook | None = None,
        on_needs_human: Callable[[Alert], None] | None = None,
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
        self.on_event = on_event or _ignore
        # Told each time an action starts to wait for a person. Called in the action's turn,
        # so it should return quickly; an error in it is reported as an event, not raised.
        self.on_needs_human = on_needs_human
        self._unkeyed_calls = itertools.count(1)  # next() is atomic, so threads may share it
        # Redacted argument values, by action, while the action may still be sent. Only the
        # thread whose turn it is touches an action's entry.
        self._hidden: dict[str, dict[str, Any]] = {}
        # A reply with redacted fields, whole, by action, for the receipt of the call that got
        # it. The same rule applies.
        self._replies: dict[str, dict[str, Any]] = {}

    def guards(self, tool: str) -> bool:
        return tool in self.contracts

    # ---- public API ----------------------------------------------------------------------

    def call(
        self,
        tool: str,
        args: Mapping[str, Any],
        turn: int = 0,
        call_id: str | None = None,
        caller: Caller | None = None,
    ) -> Receipt:
        """Handle one call to a guarded tool. Calls for one action take turns; calls for other
        actions go ahead meanwhile, from other threads. `caller`: for a caller that may stop
        waiting before the answer (see Caller)."""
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
        # Redacted arguments never reach the journal: it keeps a marker, and this guard the
        # values, in memory, for as long as the action may still have to be sent.
        hidden = {name: args[name] for name in contract.redact if name in args}
        args.update(dict.fromkeys(hidden, REDACTED))
        # The journal must keep the arguments exactly, since it is what gets sent; one it
        # cannot keep stops the call here, before anything is recorded or sent.
        record_args(args)
        identity = self._identity(tool, args, contract, model_key)
        label = describe(tool, args, contract.identify)
        with self.journal.holding(self.scope, identity):
            return self._handle(
                tool, args, contract, identity, label, turn, call_id, caller, hidden
            )

    def _handle(
        self,
        tool: str,
        args: dict[str, Any],
        contract: Contract,
        identity: str,
        label: str,
        turn: int,
        call_id: str | None,
        caller: Caller | None,
        hidden: dict[str, Any],
    ) -> Receipt:
        again = self._same_call(call_id, identity)
        target, decision = (again, "rerun") if again else self._match(identity, turn)
        if target is None:
            action, created = self._create(tool, identity, args, contract, turn, call_id)
            if hidden:
                self._hidden.setdefault(action.action_id, hidden)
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
            if hidden:  # values another process lost: this call's are the ones asked for now
                self._hidden.setdefault(action.action_id, hidden)
            if call_id is not None:
                self.journal.bind_call_id(self.scope, call_id, action.action_id)
            self._emit_decision(action, decision, turn)
            try:
                if action.state == State.ESCALATED and isinstance(contract, Keyed | Natural):
                    # Resending is always safe here, so a repeated call earns a fresh try.
                    budget_start = action.attempts
                    action = self._resend(action, contract)
                    action = self._resolve(action, contract, budget_start)
                elif action.state in UNFINISHED:
                    # Settle it only if no running worker is: then it was left by a crash.
                    claimed = self.journal.claim(action)
                    if claimed is None:  # held elsewhere, or it moved on: answer as it is now
                        action = self.journal.get(action.action_id)
                    else:  # nobody is sending it, so settle it as recover() would
                        if claimed.state != State.UNKNOWN:
                            claimed = self._move(
                                claimed, State.UNKNOWN, detail="interrupted by a crash"
                            )
                        action = self._resolve(claimed, contract)
            except Busy:  # another worker took it first: answer with what it did
                action = self.journal.get(action.action_id)
        if action.state in UNFINISHED and not self.journal.held_elsewhere(action):
            try:
                action = self._resolve(action, contract)
            except Busy:
                action = self.journal.get(action.action_id)
        if action.state in (State.DONE, State.FAILED):  # it will never be sent again
            self._hidden.pop(action.action_id, None)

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
        receipt = make_receipt(action, decision, label, busy=self.journal.held_elsewhere(action))
        reply = self._replies.pop(action.action_id, None)
        if reply is not None and receipt.status == "done":
            receipt = replace(receipt, result=reply)  # this call got it: it may see all of it
        if caller is None:
            self.journal.mark_shown(self.session, action.action_id, receipt.status, now)
        elif not caller.deliver(self, receipt, now):
            self.on_event("guard.receipt_lost", {"action_id": action.action_id})
        return receipt

    def recover(self) -> list[Action]:
        """Settle every action an interrupted run left unfinished. Call before acting again.
        An action that a running worker is carrying out is left to it."""
        settled = []
        for found in self.journal.unfinished(self.scope):
            with self.journal.holding(self.scope, found.identity):
                action = self.journal.claim(found)
                if action is None:
                    continue  # a running worker has it, or it moved on meanwhile
                done = self._recover_one(action)
                self._replies.pop(action.action_id, None)  # no caller to show it to
                if done is not None:
                    settled.append(done)
                    if done.state in (State.DONE, State.FAILED):
                        self._hidden.pop(done.action_id, None)
        self.on_event("guard.recovered", {"actions": [a.action_id for a in settled]})
        return settled

    def _recover_one(self, action: Action) -> Action | None:
        """Settle one action left unfinished; None if another worker took it over first."""
        try:
            if action.state != State.UNKNOWN:
                action = self._move(action, State.UNKNOWN, detail="interrupted by a crash")
            contract = self.contracts.get(action.tool)
            if contract is None:
                return self._move(action, State.ESCALATED, detail="no contract")
            return self._resolve(action, contract)
        except Busy:
            return None

    def receipt_lost(self, receipt: Receipt) -> None:
        """Say that the caller never got this receipt, for example because it stopped
        waiting. The action stays as it is, and asking for it again counts as a retry."""
        self.journal.forget_shown(self.session, receipt.action_id)
        self.on_event("guard.receipt_lost", {"action_id": receipt.action_id})

    def resolve_by_person(self, action_id: str, happened: bool) -> Action:
        """Record a person's answer for an escalated action. Not in the action's turn: the
        journal checks and changes it in one transaction, a call working on it notices, and a
        person should not have to wait for a call to end, or block the one making it."""
        action = self.journal.resolve_by_person(action_id, happened, now=self.clock.now())
        self._hidden.pop(action_id, None)
        self.on_event(
            "guard.state",
            {
                "action_id": action_id,
                "from": State.ESCALATED.value,
                "to": action.state.value,
                "detail": action.detail,
                "attempt": action.attempts,
            },
        )
        return action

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
        unique = f"{self.session}/{next(self._unkeyed_calls)}"
        return identity_of(tool, {"unkeyed_call": unique}, ["unkeyed_call"])

    def _same_call(self, call_id: str | None, identity: str) -> Action | None:
        """The action this very call already asked for. One that failed does not count:
        nothing happened then, so it may be sent. An ID given to a different action is not
        taken at its word."""
        if call_id is None:
            return None
        action = self.journal.action_for_call_id(self.scope, call_id)
        if action is None or action.identity != identity or action.state == State.FAILED:
            return None
        return action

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
        self,
        tool: str,
        identity: str,
        args: dict[str, Any],
        contract: Contract,
        turn: int,
        call_id: str | None,
    ) -> tuple[Action, bool]:
        """Commit a new occurrence as SENDING. Returns (action, created by this call)."""
        occurrence = self.journal.next_occurrence(self.scope, identity)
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
                call_id=call_id,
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
            action.action_id,
            new,
            now=self.clock.now(),
            detail=detail,
            result=result,
            sent=sent,
            expect=action.state,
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
        if new == State.ESCALATED and self.on_needs_human is not None:
            self._alert(moved, self.on_needs_human)
        return moved

    def _alert(self, action: Action, notify: Callable[[Alert], None]) -> None:
        contract = self.contracts.get(action.tool)
        identify = contract.identify if contract else ()
        alert = Alert(
            action_id=action.action_id,
            action=describe(action.tool, action.args, identify),
            why=action.detail,
            task=action.scope,
            at=action.updated_at,
        )
        try:
            notify(alert)
        except Exception as error:  # telling someone must never break the guard
            self.on_event(
                "guard.alert_failed",
                {"action_id": action.action_id, "error": f"{type(error).__name__}: {error}"},
            )

    def _sendable(self, action: Action, contract: Contract) -> dict[str, Any] | None:
        """The arguments to send for this action, or None if a redacted one was lost."""
        args = dict(action.args)
        missing = [name for name in contract.redact if args.get(name) == REDACTED]
        if missing:
            hidden = self._hidden.get(action.action_id, {})
            if any(name not in hidden for name in missing):
                return None
            args.update({name: hidden[name] for name in missing})
        return args

    def _dispatch(self, action: Action, contract: Contract) -> Action:
        """Send an action already committed as SENDING, and record the result."""
        args = self._sendable(action, contract)
        if args is None:  # cannot happen right after _resend checked, or for a new action
            return self._move(action, State.UNKNOWN, detail="redacted arguments are gone")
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
            return self._done(action, contract, reply.payload, detail="")
        if reply.status == "rejected":
            return self._move(action, State.FAILED, detail=reply.detail or "rejected")
        return self._move(action, State.UNKNOWN, detail=f"{reply.status}: {reply.detail}")

    def _done(
        self, action: Action, contract: Contract, result: dict[str, Any], detail: str
    ) -> Action:
        """Record the action as done, keeping out of the journal what the contract redacts."""
        if not contract.redact_result:
            return self._move(action, State.DONE, result=result, detail=detail)
        self._replies[action.action_id] = result
        return self._move(
            action, State.DONE, result=without(result, contract.redact_result), detail=detail
        )

    def _resend(self, action: Action, contract: Contract) -> Action:
        if self._sendable(action, contract) is None:
            # Sending it without them would be a different request; a person decides.
            if action.state == State.ESCALATED:
                return action
            return self._move(
                action,
                State.ESCALATED,
                detail="cannot send again: its redacted arguments were not kept",
            )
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
                answer = self._check(action, contract)
                if answer.verdict == "error":
                    return self._move(action, State.ESCALATED, detail="lookup failed")
                if answer.verdict == "unsure":
                    return self._move(
                        action, State.ESCALATED, detail=f"the lookup cannot tell: {answer.why}"
                    )
                if answer.verdict == "stale":
                    return self._move(
                        action,
                        State.ESCALATED,
                        detail="the lookup cannot show that it is up to date",
                    )
                if answer.verdict == "found":
                    action = self._done(action, contract, dict(answer.item), "found by lookup")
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

    def _check(self, action: Action, contract: Lookup) -> Answer:
        """Look the action up once the settle time has passed. "absent" means not found in an
        answer that may be trusted; "stale" means no answer was recent enough for that."""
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
                return Answer("error")
            answer = read_reply(action, contract, reply.payload)
            if answer.verdict == "found" or contract.as_of_field is None:
                return answer
            as_of = moment(at(reply.payload, contract.as_of_field))
            if as_of is None:
                break
            behind = cutoff - as_of.seconds
            if behind <= 0:
                return answer
        return Answer("stale")
