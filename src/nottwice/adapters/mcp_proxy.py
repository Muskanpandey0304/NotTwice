"""Put the guard in front of any MCP server, with no change to the client or the server.

    nottwice mcp-proxy --contracts contracts.toml -- <command that starts the server>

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

Needs the optional extra: pip install "nottwice[mcp]".
"""

from __future__ import annotations

import itertools
import json
import threading
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import anyio
import anyio.from_thread
import anyio.to_thread
from mcp import ClientSession, StdioServerParameters, stdio_client, types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from nottwice.core import Contract, Guard, Journal, Keyed, Lookup, Receipt, Reply, SystemClock
from nottwice.core.contracts import with_numbers

from .contracts_file import load_contracts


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

    def __init__(self, session: ClientSession, timeout: float = 30.0) -> None:
        self.session = session
        self.timeout = timeout
        self.schemas: dict[str, Mapping[str, Any]] = {}  # the upstream's input schemas

    def learn(self, tools: Sequence[Any]) -> None:
        self.schemas.update({tool.name: tool.input_schema for tool in tools})

    def send(self, tool: str, args: Mapping[str, Any]) -> Reply:
        if refusal := refusal_of(self.schemas.get(tool, {}), args):
            return Reply("rejected", detail=refusal)
        try:
            result = anyio.from_thread.run(self._call, tool, dict(args))
        except TimeoutError:
            return Reply("timeout", detail=f"no answer within {self.timeout:.0f} seconds")
        except Exception as error:  # the call may or may not have reached the server
            return Reply("error", detail=f"{type(error).__name__}: {error}")
        return reply_from(result)

    async def _call(self, tool: str, args: dict[str, Any]) -> Any:
        # Shielded: a client that stops waiting must not cut off a request already on its
        # way, or the journal never learns what happened.
        with anyio.CancelScope(shield=True), anyio.fail_after(self.timeout):
            return await self.session.call_tool(tool, args)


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


def list_server_tools(command: Sequence[str]) -> list[Any]:
    """Start an MCP server, ask it for its tools, and stop it. No tool is called."""

    async def listing() -> list[Any]:
        params = StdioServerParameters(command=command[0], args=list(command[1:]))
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            return await all_tools(session)

    return anyio.run(listing)


def serve(
    contracts_path: Path, command: Sequence[str], *, journal: Path, task: str | None = None
) -> None:
    """`task` names the task this proxy serves, so that a restart of it does not repeat what it
    did. Without it, what an earlier run was told was done can be asked for again."""
    anyio.run(_main, contracts_path, list(command), journal, task)


async def _main(
    contracts_path: Path, command: list[str], journal_path: Path, task: str | None
) -> None:
    contracts = load_contracts(contracts_path)
    upstream_params = StdioServerParameters(command=command[0], args=command[1:])
    async with (
        stdio_client(upstream_params) as (up_read, up_write),
        ClientSession(up_read, up_write) as upstream,
    ):
        await upstream.initialize()
        transport = McpTransport(upstream)
        transport.learn(await all_tools(upstream))
        for name, schema in transport.schemas.items():
            if name in contracts:
                contracts[name] = with_numbers(contracts[name], number_arguments(schema))
        guard = Guard(
            journal=Journal(journal_path),
            transport=transport,
            contracts=contracts,
            clock=SystemClock(),
            scope="mcp" if task is None else task,
            scope_is_one_task=task is not None,
            session=uuid.uuid4().hex,
        )
        lock = threading.Lock()
        turns = itertools.count(1)

        def guarded(name: str, args: dict[str, Any]) -> Receipt:
            with lock:  # the journal is used by one call at a time
                receipt = guard.call(name, args, next(turns))
                try:
                    anyio.from_thread.check_cancelled()
                except BaseException:  # the client stopped waiting and will never see this
                    guard.receipt_lost(receipt)
                    raise
                return receipt

        def recover() -> None:
            with lock:
                guard.recover()

        await anyio.to_thread.run_sync(recover)

        async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
            listed = await upstream.list_tools(params=params)
            transport.learn(listed.tools)
            return types.ListToolsResult(
                tools=as_offered(listed.tools, contracts), next_cursor=listed.next_cursor
            )

        async def call_tool(ctx: Any, params: Any) -> Any:
            name, args = params.name, dict(params.arguments or {})
            if name not in contracts:
                return await upstream.call_tool(name, args)
            receipt = await anyio.to_thread.run_sync(guarded, name, args)
            return receipt_result(receipt)

        server: Server[Any] = Server(
            "nottwice-proxy", on_list_tools=list_tools, on_call_tool=call_tool
        )
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
