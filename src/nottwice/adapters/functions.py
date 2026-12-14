"""Guard plain Python functions: the simplest way to use NotTwice in your own agent.

    tools = GuardedTools("nottwice.db")

    @tools.read
    def find_tickets(customer_id): ...

    @tools.guarded(Keyed(identify=("order_id", "amount")))
    def refund(order_id, amount, idempotency_key): ...

    tools.recover()                                  # once at start-up
    receipt = tools.call("refund", {"order_id": "1042", "amount": 10})
    report = tools.report("done")                    # the agent's claim, checked

A tool signals what happened through how it returns:
- return a value (a dict is kept as is)  -> done
- raise ToolRejected                     -> definitely not done (for example invalid input)
- raise TimeoutError or anything else    -> outcome unknown; the contract decides what next
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TypeVar

from nottwice.core import Clock, Contract, Guard, Journal, Receipt, Reply, Report, SystemClock

F = TypeVar("F", bound=Callable[..., Any])


class ToolRejected(Exception):
    """Raise from a tool when the request was refused and nothing happened."""


class FunctionTransport:
    def __init__(self) -> None:
        self.functions: dict[str, Callable[..., Any]] = {}

    def send(self, tool: str, args: Mapping[str, Any]) -> Reply:
        function = self.functions[tool]
        try:
            result = function(**args)
        except ToolRejected as error:
            return Reply("rejected", detail=str(error))
        except TimeoutError as error:
            return Reply("timeout", detail=str(error))
        except Exception as error:  # an unknown failure: the action may or may not have happened
            return Reply("error", detail=f"{type(error).__name__}: {error}")
        return Reply("ok", result if isinstance(result, dict) else {"result": result})


class GuardedTools:
    def __init__(
        self,
        journal: str | Path = "nottwice.db",
        *,
        task: str | None = None,
        session: str | None = None,
        clock: Clock | None = None,
    ) -> None:
        """`task` names the task the calls belong to. Give it when a task can be restarted:
        the restarted task then does not repeat what it already did. Without it every run
        stands on its own, and only an action whose result never reached the agent counts as
        already asked for."""
        self.transport = FunctionTransport()
        self.contracts: dict[str, Contract] = {}
        self.guard = Guard(
            journal=Journal(journal),
            transport=self.transport,
            contracts=self.contracts,
            clock=clock or SystemClock(),
            scope="default" if task is None else task,
            scope_is_one_task=task is not None,
            session=session or uuid.uuid4().hex,
        )
        self._turn = 0

    def read(self, function: F) -> F:
        """Register a read-only tool (for example the lookup a Lookup contract uses)."""
        self.transport.functions[function.__name__] = function
        return function

    def guarded(self, contract: Contract) -> Callable[[F], F]:
        """Register a tool that changes something, with its contract."""

        def register(function: F) -> F:
            self.transport.functions[function.__name__] = function
            self.contracts[function.__name__] = contract
            return function

        return register

    def recover(self) -> None:
        """Settle actions a previous process left unfinished. Call once at start-up."""
        self.guard.recover()

    def report(self, claimed: str) -> Report:
        """The agent's final status, checked against the journal. Show this status, and the
        unresolved actions, instead of trusting the agent's own claim."""
        return self.guard.check_report(claimed)

    def call(self, tool: str, args: Mapping[str, Any], turn: int | None = None) -> Receipt:
        """Call a guarded tool. Give the agent's turn number if you have one; calls in the
        same turn are never treated as retries of each other."""
        if turn is None:
            self._turn += 1
            turn = self._turn
        return self.guard.call(tool, args, turn)
