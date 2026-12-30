"""Guard plain Python functions: the simplest way to use NotTwice in your own agent.

    tools = GuardedTools("nottwice.db")

    @tools.read
    def find_tickets(customer_id): ...

    @tools.guarded(Keyed(identify=("order_id", "amount")))
    def refund(order_id, amount, idempotency_key): ...

    tools.recover()                                  # once at start-up
    receipt = tools.call("refund", {"order_id": "1042", "amount": 10})
    report = tools.report("done")                    # the agent's claim, checked

Tools may be `async def`. Inside an event loop use `await tools.acall(...)` and
`await tools.arecover()`; outside one, `call` and `recover` run them too. Calls for one
action take turns; calls for other actions run at the same time, from threads or tasks.

A tool signals what happened through how it returns:
- return a value (a dict is kept as is)  -> done
- raise ToolRejected                     -> definitely not done (for example invalid input)
- raise TimeoutError or anything else    -> outcome unknown; the contract decides what next
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import itertools
import threading
import types
import uuid
from collections.abc import Awaitable, Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import ContextVar
from decimal import Decimal
from pathlib import Path
from typing import Any, TypeVar, Union, get_args, get_origin, get_type_hints

from nottwice.core import (
    Action,
    Clock,
    Contract,
    Guard,
    Journal,
    Lookup,
    Receipt,
    Reply,
    Report,
    SystemClock,
)
from nottwice.core.contracts import with_numbers

F = TypeVar("F", bound=Callable[..., Any])
T = TypeVar("T")

# The transport whose async tool is running here, so that a call from inside it is noticed.
_inside: ContextVar[FunctionTransport | None] = ContextVar("nottwice_inside", default=None)


class ToolRejected(Exception):
    """Raise from a tool when the request was refused and nothing happened."""


def _loop_is_running() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _refusal(function: Callable[..., Any], args: Mapping[str, Any]) -> str | None:
    """Why `function(**args)` cannot work, or None. It is asked before the call, so a refusal
    means for certain that nothing happened."""
    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):  # Python cannot describe it, so there is nothing to check
        return None
    # A decorator may fill arguments in by itself, so only an unwrapped function can be said
    # to miss one.
    bind = signature.bind_partial if hasattr(function, "__wrapped__") else signature.bind
    try:
        bind(**args)
    except TypeError as error:
        return f"bad arguments: {error}"
    return None


def _number_parameters(function: Callable[..., Any]) -> set[str]:
    """The parameters declared as numbers, so that "10" and "10.00" are one value there."""
    try:
        hints = get_type_hints(function)
    except Exception:  # an annotation that cannot be evaluated
        return set()
    numbers = set()
    for name, hint in hints.items():
        union = get_origin(hint) in (Union, types.UnionType)
        options = [o for o in get_args(hint) if o is not type(None)] if union else [hint]
        if name != "return" and all(o in (int, float, Decimal) for o in options):
            numbers.add(name)
    return numbers


class FunctionTransport:
    def __init__(self) -> None:
        self.functions: dict[str, Callable[..., Any]] = {}
        self.thread = threading.local()  # thread.loop: where `acall` wants async tools to run
        # Exceptions a framework uses to steer itself. They are not a tool's failure.
        self.passthrough: tuple[type[Exception], ...] = ()

    def send(self, tool: str, args: Mapping[str, Any]) -> Reply:
        function = self.functions.get(tool)
        if function is None:  # nothing was called, so nothing happened
            return Reply("rejected", detail=f"there is no tool named {tool!r}")
        if refusal := _refusal(function, args):
            return Reply("rejected", detail=refusal)
        try:
            result = function(**args)
            if inspect.isawaitable(result):  # an async tool has done nothing yet
                result = self._wait_for(result)
        except self.passthrough:
            raise
        except ToolRejected as error:
            return Reply("rejected", detail=str(error))
        except TimeoutError as error:
            return Reply("timeout", detail=str(error))
        except Exception as error:  # an unknown failure: the action may or may not have happened
            return Reply("error", detail=f"{type(error).__name__}: {error}")
        return Reply("ok", result if isinstance(result, dict) else {"result": result})

    def _wait_for(self, awaitable: Awaitable[Any]) -> Any:
        async def run() -> Any:
            _inside.set(self)
            return await awaitable

        loop = getattr(self.thread, "loop", None)
        if loop is not None:
            return asyncio.run_coroutine_threadsafe(run(), loop).result()
        if inspect.iscoroutine(awaitable) and _loop_is_running():
            # A plain function handed back a coroutine, which this blocking call cannot run.
            awaitable.close()  # it never started, so nothing was sent
            raise ToolRejected("an event loop is running: use `await tools.acall(...)`")
        return asyncio.run(run())


class _Waiting:
    """Whether the caller of one `acall` still waits for its receipt. The guard asks, in the
    action's turn, just before counting the receipt as shown."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._gone = False
        self.shown = False

    def __call__(self) -> bool:
        with self._lock:
            self.shown = not self._gone
            return self.shown

    def give_up(self) -> bool:
        """The caller stopped waiting. True if the receipt was already counted as shown, so
        it has to be taken back."""
        with self._lock:
            self._gone = True
            return self.shown


class GuardedTools:
    def __init__(
        self,
        journal: str | Path = "nottwice.db",
        *,
        task: str | None = None,
        session: str | None = None,
        clock: Clock | None = None,
        parallel: int = 32,
    ) -> None:
        """`task` names the task the calls belong to. Give it when a task can be restarted:
        the restarted task then does not repeat what it already did. Without it every run
        stands on its own, and only an action whose result never reached the agent counts as
        already asked for. `parallel`: how many `acall`s may be carried out at once."""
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
        self._turns = itertools.count(1)  # next() is atomic, so threads may share it
        self._workers = ThreadPoolExecutor(max_workers=parallel, thread_name_prefix="nottwice")
        # Receipts being taken back from callers that stopped waiting; calls wait for them.
        self._taking_back = 0
        self._quiet = threading.Condition()

    def read(self, function: F) -> F:
        """Register a read-only tool (for example the lookup a Lookup contract uses)."""
        self.transport.functions[function.__name__] = function
        return function

    def guarded(self, contract: Contract) -> Callable[[F], F]:
        """Register a tool that changes something, with its contract."""

        def register(function: F) -> F:
            self.transport.functions[function.__name__] = function
            self.contracts[function.__name__] = with_numbers(contract, _number_parameters(function))
            return function

        return register

    def recover(self) -> None:
        """Settle actions a previous process left unfinished. Call once at start-up."""
        self._not_in_a_loop("recover")
        self._check_lookups(*self.contracts)
        self.guard.recover()

    async def arecover(self) -> None:
        """`recover`, for code that runs in an event loop."""
        self._check_lookups(*self.contracts)
        await self._in_worker(self.guard.recover)

    def unresolved(self) -> list[Action]:
        """The actions of this task whose outcome nobody knows."""
        return self.guard.unresolved()

    def resolve(self, action_id: str, happened: bool) -> None:
        """Record what a person found out about an action that waited for one. `action_id`
        is the receipt's, or one listed by `unresolved` or `nottwice unresolved`."""
        self.guard.resolve_by_person(action_id, happened)

    def report(self, claimed: str) -> Report:
        """The agent's final status, checked against the journal. Show this status, and the
        unresolved actions, instead of trusting the agent's own claim."""
        return self.guard.check_report(claimed)

    def call(
        self,
        tool: str,
        args: Mapping[str, Any],
        turn: int | None = None,
        *,
        call_id: str | None = None,
    ) -> Receipt:
        """Call a guarded tool. Give the agent's turn number if you have one; calls in the
        same turn are never treated as retries of each other. An async tool gets a new event
        loop each time here, so tools that share an async client need `acall`.

        `call_id` is your framework's ID for this one tool call. With it, a step that the
        framework runs again gets the answer it got before and nothing is sent twice. Never
        give one ID to two requests, not even in a later run."""
        self._not_in_a_loop("call")
        return self._call(tool, args, turn, call_id)

    async def acall(
        self,
        tool: str,
        args: Mapping[str, Any],
        turn: int | None = None,
        *,
        call_id: str | None = None,
    ) -> Receipt:
        """`call`, for code that runs in an event loop. The guard works and waits in another
        thread (sync tools run there too), and async tools run on your loop. Cancelling stops
        your wait, not a request already sent: the guard finishes it, and the next identical
        call counts as a retry."""
        waiting = _Waiting()
        return await self._in_worker(
            lambda: self._call(tool, args, turn, call_id, waiting), waiting
        )

    def _call(
        self,
        tool: str,
        args: Mapping[str, Any],
        turn: int | None,
        call_id: str | None,
        waiting: _Waiting | None = None,
    ) -> Receipt:
        self._check_lookups(tool)
        with self._quiet:  # a receipt being taken back must be gone before a retry looks
            self._quiet.wait_for(lambda: self._taking_back == 0)
        if turn is None:
            turn = next(self._turns)
        return self.guard.call(tool, args, turn, call_id, caller_waiting=waiting)

    def _check_lookups(self, *tools: str) -> None:
        """Refuse to start when a Lookup contract names a read tool that is not registered.
        Found out later, it would stop the guard in the middle of settling an action."""
        registered = self.transport.functions
        for tool in tools:
            contract = self.contracts.get(tool)
            if isinstance(contract, Lookup) and contract.lookup_tool not in registered:
                raise LookupError(
                    f"{tool}: its lookup tool {contract.lookup_tool!r} is not registered; "
                    "register it with @tools.read"
                )

    def _not_in_a_loop(self, method: str) -> None:
        """An async tool needs the event loop, which this blocking method would hold up."""
        functions = self.transport.functions.values()
        if _loop_is_running() and any(map(inspect.iscoroutinefunction, functions)):
            raise RuntimeError(
                f"an event loop is running and tools are async: use `await tools.a{method}(...)`"
            )

    async def _in_worker(self, work: Callable[[], T], waiting: _Waiting | None = None) -> T:
        if _inside.get() is self.transport:  # it would wait for itself
            raise RuntimeError("a guarded tool cannot await another guarded call")
        loop = asyncio.get_running_loop()

        def run() -> T:
            self.transport.thread.loop = loop
            try:
                return work()
            finally:
                self.transport.thread.loop = None

        # The caller's context goes with the work, as it would with asyncio.to_thread: tools
        # may read what a framework keeps there.
        job = self._workers.submit(contextvars.copy_context().run, run)
        try:
            return await asyncio.shield(asyncio.wrap_future(job))
        except asyncio.CancelledError:
            # A job that started runs to its end. If its receipt was already counted as shown,
            # take it back once it is done; calls wait until then (see _call).
            if not job.cancel() and waiting is not None and waiting.give_up():
                with self._quiet:
                    self._taking_back += 1
                # Its own thread: a worker could be waiting for this to finish.
                threading.Thread(target=self._take_back, args=(job,), daemon=True).start()
            raise

    def _take_back(self, job: Future[Any]) -> None:
        try:
            if job.exception() is None and isinstance(receipt := job.result(), Receipt):
                self.guard.receipt_lost(receipt)
        finally:
            with self._quiet:
                self._taking_back -= 1
                self._quiet.notify_all()
