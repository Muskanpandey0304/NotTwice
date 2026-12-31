"""Put the guard in front of any MCP server, with no change to the client or the server.

    nottwice mcp-proxy --contracts contracts.toml -- <command that starts the server>
    nottwice mcp-proxy --contracts contracts.toml --url https://example.com/mcp

The server is either started by the proxy and spoken to over stdio, or reached at the URL of
its Streamable HTTP endpoint, with any headers it needs (such as an Authorization header).

The proxy talks to its own clients over stdio, or listens for them over Streamable HTTP:

    nottwice mcp-proxy --contracts contracts.toml --listen 127.0.0.1:8800 -- <command>

Each client connection is its own agent session, and all of them share one journal. Anyone
who can reach a listening proxy can call the server's tools with its credentials, so it
listens beyond this machine only with a token that every request must carry.

Calls to tools named in the contracts file go through the guard and return its receipt; other
tools pass straight through. The proxy lists the upstream server's tools unchanged, except for
the guarded ones: it hides the arguments the guard fills in itself (the key of Keyed tools,
the reference and expiry of Lookup tools), and the output schema, because the answer is a
receipt and not the tool's own output.

How upstream results are read: a result marked as an error whose text starts with
"rejected:" means nothing happened. Any other error, or no answer within the timeout, is
an unknown outcome, which the guard settles as the tool's contract allows.

A client that stops waiting does not stop the guard: the request runs to its end, and since
the client never got the receipt, its next identical call is a retry. The proxy learns this
from MCP's cancellation notice.

If the server goes away (it restarts, or the program the proxy started ends), the proxy
connects again, waiting longer between tries up to 30 seconds. A call that fails is first
checked with a ping, so one bad call does not cut off the others. A guarded call made while
the server cannot be reached is an unknown outcome, settled as the tool's contract allows.

Needs the optional extra: pip install "nottwice[mcp]".
"""

from __future__ import annotations

import hmac
import itertools
import json
import os
import string
import sys
import uuid
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
import anyio.from_thread
import anyio.to_thread
import httpx2
from mcp import ClientSession, StdioServerParameters, stdio_client, types
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from nottwice.core import (
    Alert,
    Caller,
    Contract,
    Guard,
    Journal,
    Keyed,
    Lookup,
    Receipt,
    Reply,
    SystemClock,
)
from nottwice.core.contracts import with_numbers

from .contracts_file import load_contracts


@dataclass(frozen=True)
class Upstream:
    """The MCP server behind the proxy: a command that starts it (stdio), or the URL of its
    Streamable HTTP endpoint with the headers to send it."""

    command: tuple[str, ...] = ()
    url: str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if bool(self.command) == bool(self.url):
            raise ValueError("give either the command that starts the server or its URL")
        if self.headers and not self.url:
            raise ValueError("headers are sent only to a server reached by URL")


_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class Listen:
    """Where the proxy listens for its clients over Streamable HTTP. `token`: every request
    must carry "Authorization: Bearer <token>". It is required beyond this machine."""

    host: str
    port: int
    token: str | None = None

    def __post_init__(self) -> None:
        if self.host not in _LOOPBACK and not self.token:
            raise ValueError(
                f"listening on {self.host} lets other machines call the server's tools: "
                "give a token, or listen on 127.0.0.1"
            )

    @classmethod
    def parse(cls, text: str, token: str | None = None) -> Listen:
        """From "HOST:PORT"; a missing host means 127.0.0.1."""
        host, colon, port = text.rpartition(":")
        if not colon or not port.isdigit():
            raise ValueError(f"an address is written HOST:PORT, not {text!r}")
        return cls(host.strip("[]") or "127.0.0.1", int(port), token)


def require_token(app: Any, token: str) -> Any:
    """`app`, answering 401 to an HTTP request that does not carry the token."""
    expected = f"Bearer {token}".encode()

    async def checked(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            given = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(given, expected):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [(b"www-authenticate", b"Bearer")],
                    }
                )
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await app(scope, receive, send)

    return checked


def header(text: str, environ: Mapping[str, str] = os.environ) -> tuple[str, str]:
    """A header from "Name: value". `${NAME}` in the value is read from the environment, so a
    secret can stay out of the command line and out of an MCP client's settings file."""
    name, colon, value = text.partition(":")
    name = name.strip()
    if not colon or not name:
        raise ValueError(f"a header is written 'Name: value', not {text!r}")
    try:
        value = string.Template(value.strip()).substitute(environ)
    except KeyError as missing:
        raise ValueError(f"header {name}: no environment variable {missing}") from None
    except ValueError:
        raise ValueError(f"header {name}: write a literal $ as $$") from None
    return name, value


@asynccontextmanager
async def connect(upstream: Upstream) -> AsyncIterator[ClientSession]:
    """An initialized session with the server, over stdio or HTTP."""
    if upstream.url:
        async with (
            # The MCP library's own timeouts: a server may hold a reply stream open.
            httpx2.AsyncClient(
                headers=dict(upstream.headers), timeout=httpx2.Timeout(30.0, read=300.0)
            ) as http,
            streamable_http_client(upstream.url, http_client=http) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            yield session
    else:
        command = upstream.command
        # The server gets the proxy's whole environment, as it would if the client started it
        # itself: a token set for the proxy in the client's settings is meant for the server.
        params = StdioServerParameters(
            command=command[0], args=list(command[1:]), env=dict(os.environ)
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            yield session


class Unreachable(Exception):
    """The server could not be reached, so nothing was sent to it."""


class Link:
    """The connection to the server, opened again whenever it breaks. It lives in one task
    (`run`), since the MCP library's connections must be opened and closed by the same task;
    calls from other tasks borrow its session."""

    def __init__(
        self,
        upstream: Upstream,
        opened: Callable[[ClientSession], Awaitable[None]] | None = None,
        wait: float = 30.0,
    ) -> None:
        self.upstream = upstream
        self.opened = opened  # run on each new session before it is used
        self.wait = wait  # how long a call waits for the server to come back
        self.session: ClientSession | None = None
        self._up = anyio.Event()
        self._broken = anyio.Event()

    async def run(self, *, task_status: Any = anyio.TASK_STATUS_IGNORED) -> None:
        """Keep a session open until cancelled. Fails if the first connection does."""
        started, delay = False, 1.0
        while True:
            try:
                async with connect(self.upstream) as session:
                    if self.opened is not None:
                        await self.opened(session)
                    self._broken = anyio.Event()
                    self.session = session
                    self._up.set()
                    if not started:
                        started = True
                        task_status.started()
                    delay = 1.0
                    await self._broken.wait()
                    continue  # it answered no ping: connect again at once
            except Exception as error:
                if not started:
                    raise
                print(f"nottwice proxy: lost the server ({error})", file=sys.stderr, flush=True)
            finally:
                self.session = None
                if self._up.is_set():
                    self._up = anyio.Event()
            await anyio.sleep(delay)
            delay = min(delay * 2, 30.0)

    async def current(self) -> ClientSession:
        """The open session, after waiting up to `wait` seconds for one."""
        with anyio.move_on_after(self.wait):
            await self._up.wait()
        if self.session is None:
            raise Unreachable(f"the server did not answer within {self.wait:g} seconds")
        return self.session

    async def check(self, session: ClientSession) -> None:
        """After a call on `session` failed: open a new one if it answers no ping."""
        if session is not self.session:
            return  # already being replaced
        try:
            with anyio.fail_after(5.0):
                await session.send_ping()
        except Exception:
            if session is self.session:
                self._broken.set()


async def run_server(server: Server[Any], listen: Listen | None, name: str) -> None:
    """Serve one client over stdio, or, with `listen`, clients over Streamable HTTP. The
    sessions are stateful, so each client keeps one session for all its requests."""
    if listen is None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
        return
    import uvicorn  # comes with the mcp package

    app = server.streamable_http_app(host=listen.host)
    if listen.token:
        app = require_token(app, listen.token)
    print(
        f"{name} listening on http://{listen.host}:{listen.port}/mcp", file=sys.stderr, flush=True
    )
    config = uvicorn.Config(app, host=listen.host, port=listen.port, log_level="warning")
    await uvicorn.Server(config).serve()


def reply_from(result: Any) -> Reply:
    blocks = getattr(result, "content", None) or []
    text = "\n".join(
        str(getattr(b, "text", "")) for b in blocks if getattr(b, "type", "") == "text"
    )
    if getattr(result, "is_error", False):
        lowered = text.strip().lower()
        if lowered.startswith("rejected:"):
            return Reply("rejected", detail=text)
        if lowered.startswith("timeout"):
            return Reply("timeout", detail=text)
        return Reply("error", detail=text)
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return Reply("ok", structured)
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, list):
        return Reply("ok", {"result": parsed})
    return Reply("ok", parsed if isinstance(parsed, dict) else {"text": text})


def refusal_of(schema: Mapping[str, Any], args: Mapping[str, Any]) -> str | None:
    """Why the server would refuse these arguments without running anything, or None. Only
    what its input schema makes certain: a value of the wrong type may still be converted."""
    missing = [name for name in schema.get("required", []) if name not in args]
    if missing:
        return f"bad arguments: missing {', '.join(missing)}"
    if schema.get("additionalProperties") is False and not schema.get("patternProperties"):
        unknown = [name for name in args if name not in schema.get("properties", {})]
        if unknown:
            return f"bad arguments: unknown {', '.join(unknown)}"
    return None


def number_arguments(schema: Mapping[str, Any]) -> set[str]:
    """The arguments the input schema declares as numbers, optional ones included."""
    numbers = set()
    for name, declared in schema.get("properties", {}).items():
        if not isinstance(declared, Mapping):  # a schema may also be just true or false
            continue
        kinds: set[str] = set()
        for option in declared.get("anyOf", [declared]):
            kind = option.get("type") if isinstance(option, Mapping) else None
            kinds.update(map(str, kind) if isinstance(kind, list) else [str(kind)])
        kinds.discard("null")
        if kinds and kinds <= {"number", "integer"}:
            numbers.add(name)
    return numbers


class McpTransport:
    """Lets the (synchronous) guard call the upstream server from a worker thread."""

    def __init__(self, link: Link, timeout: float = 30.0) -> None:
        self.link = link
        self.timeout = timeout
        self.schemas: dict[str, Mapping[str, Any]] = {}  # the upstream's input schemas

    def learn(self, tools: Sequence[Any]) -> None:
        self.schemas.update({tool.name: tool.input_schema for tool in tools})

    def send(self, tool: str, args: Mapping[str, Any]) -> Reply:
        if refusal := refusal_of(self.schemas.get(tool, {}), args):
            return Reply("rejected", detail=refusal)
        try:
            result = anyio.from_thread.run(self._call, tool, dict(args))
        except Unreachable as error:  # not sent; but an earlier try of it may have been
            return Reply("error", detail=f"{error}, so nothing was sent this time")
        except TimeoutError:
            return Reply("timeout", detail=f"no answer within {self.timeout:g} seconds")
        except Exception as error:  # the call may or may not have reached the server
            return Reply("error", detail=f"{type(error).__name__}: {error}")
        return reply_from(result)

    async def _call(self, tool: str, args: dict[str, Any]) -> Any:
        # Shielded: a client that stops waiting must not cut off a request already on its
        # way, or the journal never learns what happened.
        with anyio.CancelScope(shield=True):
            session = await self.link.current()
            try:
                with anyio.fail_after(self.timeout):
                    return await session.call_tool(tool, args)
            except Exception:
                await self.link.check(session)
                raise


def as_offered(tools: Sequence[Any], contracts: Mapping[str, Contract]) -> list[Any]:
    """The upstream tools as the proxy lists them. A guarded tool loses the arguments the
    guard fills in, and its output schema: a client checks an answer against that schema, and
    would report a failure for a receipt, after the action had been carried out."""
    offered = []
    for tool in tools:
        contract = contracts.get(tool.name)
        if contract is not None:
            owned: tuple[str | None, ...] = ()
            if isinstance(contract, Keyed):
                owned = (contract.key_param,)
            elif isinstance(contract, Lookup):
                owned = (contract.ref_param, contract.expiry_param)
            schema = json.loads(json.dumps(tool.input_schema))
            for name in filter(None, owned):
                schema.get("properties", {}).pop(name, None)
                if name in schema.get("required", []):
                    schema["required"].remove(name)
            tool = tool.model_copy(update={"input_schema": schema, "output_schema": None})
        offered.append(tool)
    return offered


def receipt_result(receipt: Receipt) -> types.CallToolResult:
    text = json.dumps(receipt.to_dict(), sort_keys=True, default=str)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)], is_error=receipt.status != "done"
    )


async def all_tools(session: ClientSession) -> list[Any]:
    """Every tool the server lists, page by page."""
    page = await session.list_tools()
    tools = list(page.tools)
    while page.next_cursor:
        cursor = types.PaginatedRequestParams(cursor=page.next_cursor)
        page = await session.list_tools(params=cursor)
        tools += page.tools
    return tools


def list_server_tools(server: Upstream) -> list[Any]:
    """Ask an MCP server for its tools, starting it first if it is a command. No tool is
    called."""

    async def listing() -> list[Any]:
        async with connect(server) as session:
            return await all_tools(session)

    return anyio.run(listing)


def serve(
    contracts_path: Path,
    server: Upstream,
    *,
    journal: Path,
    task: str | None = None,
    listen: Listen | None = None,
    on_needs_human: Callable[[Alert], None] | None = None,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
    call_timeout: float = 30.0,
) -> None:
    """`task` names the task this proxy serves, so that a restart of it does not repeat what it
    did. Without it, what an earlier run was told was done can be asked for again. `listen`:
    serve clients over HTTP there, instead of one client over stdio. `on_needs_human`: told
    each time an action starts to wait for a person. `on_event`: told of each decision and
    change of state. `call_timeout`: how long to wait for the server's answer to a guarded
    call before its outcome counts as unknown."""
    anyio.run(
        _main,
        contracts_path,
        server,
        journal,
        task,
        listen,
        on_needs_human,
        on_event,
        call_timeout,
    )


async def _main(
    contracts_path: Path,
    remote: Upstream,
    journal_path: Path,
    task: str | None,
    listen: Listen | None,
    on_needs_human: Callable[[Alert], None] | None,
    on_event: Callable[[str, dict[str, Any]], None] | None,
    call_timeout: float,
) -> None:
    contracts = load_contracts(contracts_path)

    async def opened(session: ClientSession) -> None:
        transport.learn(await all_tools(session))

    link = Link(remote, opened)
    transport = McpTransport(link, timeout=call_timeout)
    async with anyio.create_task_group() as connection:
        await connection.start(link.run)
        for name, schema in transport.schemas.items():
            if name in contracts:
                contracts[name] = with_numbers(contracts[name], number_arguments(schema))
        journal = Journal(journal_path)

        def new_guard() -> Guard:
            return Guard(
                journal=journal,
                transport=transport,
                contracts=contracts,
                clock=SystemClock(),
                scope="mcp" if task is None else task,
                scope_is_one_task=task is not None,
                session=uuid.uuid4().hex,
                on_needs_human=on_needs_human,
                on_event=on_event,
            )

        # Each client connection is one agent session, with a guard of its own.
        guards: weakref.WeakKeyDictionary[Any, Guard] = weakref.WeakKeyDictionary()

        def guard_for(connection: Any) -> Guard:
            if connection not in guards:
                guards[connection] = new_guard()
            return guards[connection]

        turns = itertools.count(1)

        def client_waiting() -> bool:
            """False once the client sent MCP's cancellation notice for this call."""
            try:
                anyio.from_thread.check_cancelled()
            except BaseException:  # anyio's cancellation, raised in this worker thread
                return False
            return True

        def guarded(guard: Guard, name: str, args: dict[str, Any], caller: Caller) -> Receipt:
            # Calls for other actions go ahead meanwhile.
            return guard.call(name, args, next(turns), caller=caller)

        def recover() -> None:
            new_guard().recover()

        await anyio.to_thread.run_sync(recover)

        async def passing(call: Callable[[ClientSession], Awaitable[Any]]) -> Any:
            """`call` made on the server's session, which is checked if the call fails."""
            session = await link.current()
            try:
                return await call(session)
            except Exception:
                await link.check(session)
                raise

        async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
            # Only the page is passed on: the rest of a client's request (its protocol
            # version, in the newer one) is about its own connection, not the server's.
            cursor = getattr(params, "cursor", None)
            page = types.PaginatedRequestParams(cursor=cursor) if cursor else None
            listed = await passing(lambda session: session.list_tools(params=page))
            transport.learn(listed.tools)
            return types.ListToolsResult(
                tools=as_offered(listed.tools, contracts), next_cursor=listed.next_cursor
            )

        async def call_tool(ctx: Any, params: Any) -> Any:
            name, args = params.name, dict(params.arguments or {})
            if name not in contracts:
                return await passing(lambda session: session.call_tool(name, args))
            caller = Caller(still_waiting=client_waiting)
            try:
                receipt = await anyio.to_thread.run_sync(
                    guarded, guard_for(ctx.session), name, args, caller
                )
            except anyio.get_cancelled_exc_class():  # the client sent MCP's cancellation notice
                caller.give_up()
                raise
            return receipt_result(receipt)

        server: Server[Any] = Server(
            "nottwice-proxy", on_list_tools=list_tools, on_call_tool=call_tool
        )
        # A client's retry must reach the guard session that saw its call: run_server keeps
        # one session per client.
        await run_server(server, listen, "nottwice proxy")
        journal.close()
        connection.cancel_scope.cancel()
