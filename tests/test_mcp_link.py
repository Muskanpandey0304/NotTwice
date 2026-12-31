"""The proxy's connection to its server, when things go wrong, without a real server.

`Link` opens its sessions with `mcp_proxy.connect`; these tests put a fake in its place, so
each failure can be made to happen exactly when wanted.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest

pytest.importorskip("mcp")

import anyio
import anyio.to_thread

from nottwice.adapters import mcp_proxy
from nottwice.adapters.mcp_proxy import Link, McpTransport, Unreachable, Upstream

UPSTREAM = Upstream(command=("server",))


class FakeSession:
    """A session with the server. `ping` and `call` decide how it answers."""

    def __init__(self, number: int) -> None:
        self.number = number
        self.alive = True
        self.calls: list[str] = []
        self.call: Callable[[str], Any] = lambda tool: {"content": []}

    async def send_ping(self) -> None:
        if not self.alive:
            raise ConnectionError("no answer")

    async def call_tool(self, tool: str, args: dict[str, Any]) -> Any:
        self.calls.append(tool)
        answer = self.call(tool)
        if isinstance(answer, BaseException):
            raise answer
        if answer == "hang":
            await anyio.sleep(60)
        return answer


class FakeServer:
    """Stands in for `connect`: each connection gets a new session, or fails while `down`."""

    def __init__(self) -> None:
        self.sessions: list[FakeSession] = []
        self.down = 0  # how many of the next connections fail
        self.prepare: Callable[[FakeSession], None] = lambda session: None

    @asynccontextmanager
    async def connect(self, upstream: Upstream) -> AsyncIterator[FakeSession]:
        if self.down:
            self.down -= 1
            raise ConnectionRefusedError("the server is not running")
        session = FakeSession(len(self.sessions) + 1)
        self.prepare(session)
        self.sessions.append(session)
        yield session


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    fake = FakeServer()
    monkeypatch.setattr(mcp_proxy, "connect", fake.connect)
    return fake


async def _until(condition: Callable[[], bool]) -> None:
    with anyio.fail_after(10):
        while not condition():
            await anyio.sleep(0.01)


def test_a_session_that_answers_no_ping_is_replaced(server: FakeServer) -> None:
    opened: list[int] = []

    async def run() -> None:
        async def learn(session: Any) -> None:
            opened.append(session.number)

        link = Link(UPSTREAM, learn)
        async with anyio.create_task_group() as group:
            await group.start(link.run)
            first: Any = await link.current()  # the fakes stand in for ClientSession
            first.alive = False
            await link.check(first)  # a call on it failed, and so does a ping
            await _until(lambda: link.session is not None and link.session is not first)
            second: Any = await link.current()
            assert second.number == 2
            group.cancel_scope.cancel()

    anyio.run(run)
    assert opened == [1, 2]  # the tools are learnt again from the new session


def test_one_failed_call_does_not_replace_a_live_session(server: FakeServer) -> None:
    async def run() -> None:
        link = Link(UPSTREAM)
        async with anyio.create_task_group() as group:
            await group.start(link.run)
            first = await link.current()
            await link.check(first)  # the call failed, but the server answers pings
            assert await link.current() is first
            group.cancel_scope.cancel()

    anyio.run(run)
    assert len(server.sessions) == 1


def test_a_session_already_replaced_is_left_alone(server: FakeServer) -> None:
    async def run() -> None:
        link = Link(UPSTREAM)
        async with anyio.create_task_group() as group:
            await group.start(link.run)
            stale: Any = FakeSession(0)
            stale.alive = False
            await link.check(stale)  # some other session: nothing to do with this one
            current: Any = await link.current()
            assert current.number == 1
            group.cancel_scope.cancel()

    anyio.run(run)


def test_it_keeps_trying_while_the_server_is_down(server: FakeServer) -> None:
    async def run() -> None:
        link = Link(UPSTREAM)
        async with anyio.create_task_group() as group:
            await group.start(link.run)
            first: Any = await link.current()
            server.down = 1  # the next try fails, the one after works
            first.alive = False
            await link.check(first)
            await _until(lambda: len(server.sessions) == 2 and link.session is not None)
            group.cancel_scope.cancel()

    anyio.run(run)


def test_the_first_connection_failing_stops_the_proxy(server: FakeServer) -> None:
    server.down = 1

    async def run() -> None:
        async with anyio.create_task_group() as group:
            await group.start(Link(UPSTREAM).run)

    with pytest.raises(BaseExceptionGroup) as raised:  # anyio's task group wraps it
        anyio.run(run)
    assert raised.group_contains(ConnectionRefusedError)


def test_a_call_waits_only_so_long_for_the_server() -> None:
    async def run() -> None:
        with pytest.raises(Unreachable, match=r"within 0\.1 seconds"):
            await Link(UPSTREAM, wait=0.1).current()  # never connected

    anyio.run(run)


# ---- what a guarded call is told ----------------------------------------------------------


def _send(server: FakeServer, timeout: float, sessions: int = 1) -> Any:
    """Send one refund through a McpTransport, from a worker thread as the guard does, and
    wait until the link has opened `sessions` sessions."""
    result: dict[str, Any] = {}

    async def run() -> None:
        link = Link(UPSTREAM)
        transport = McpTransport(link, timeout=timeout)
        async with anyio.create_task_group() as group:
            await group.start(link.run)
            result["reply"] = await anyio.to_thread.run_sync(
                transport.send, "refund", {"order_id": "1"}
            )
            await _until(lambda: len(server.sessions) == sessions and link.session is not None)
            group.cancel_scope.cancel()

    anyio.run(run)
    return result["reply"]


def _first_session_answers(server: FakeServer, answer: Any, alive: bool = True) -> None:
    def prepare(session: FakeSession) -> None:
        if session.number == 1:
            session.call = lambda tool: answer
            session.alive = alive

    server.prepare = prepare


def test_no_answer_in_time_is_an_unknown_outcome(server: FakeServer) -> None:
    _first_session_answers(server, "hang")
    reply = _send(server, timeout=0.2)
    assert (reply.status, reply.detail) == ("timeout", "no answer within 0.2 seconds")


def test_a_broken_connection_is_an_unknown_outcome_and_is_replaced(server: FakeServer) -> None:
    _first_session_answers(server, ConnectionResetError("reset by peer"), alive=False)
    reply = _send(server, timeout=5, sessions=2)  # a second session, after the failed ping
    assert reply.status == "error"
    assert "ConnectionResetError: reset by peer" in reply.detail


def test_a_server_that_cannot_be_reached_was_not_sent_this_call(
    server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(self: Link) -> Any:
        raise Unreachable("the server did not answer within 5 seconds")

    monkeypatch.setattr(Link, "current", never)
    reply = _send(server, timeout=5)
    assert reply.status == "error"
    assert reply.detail.endswith("so nothing was sent this time")
    assert server.sessions[0].calls == []


def test_a_call_the_schema_rules_out_is_refused_before_sending(server: FakeServer) -> None:
    result: dict[str, Any] = {}

    async def run() -> None:
        link = Link(UPSTREAM)
        transport = McpTransport(link)
        transport.schemas["refund"] = {"type": "object", "required": ["amount"]}
        async with anyio.create_task_group() as group:
            await group.start(link.run)
            result["reply"] = await anyio.to_thread.run_sync(
                transport.send, "refund", {"order_id": "1"}
            )
            group.cancel_scope.cancel()

    anyio.run(run)
    assert result["reply"].status == "rejected"
    assert server.sessions[0].calls == []
