"""Put the guard in front of any MCP server, with no change to the client or the server.

    nottwice mcp-proxy --contracts contracts.toml -- <command that starts the server>

The proxy lists the upstream server's tools unchanged, except that it hides the idempotency
key of Keyed tools (the guard owns keys). Calls to tools named in the contracts file go
through the guard and return its receipt; other tools pass straight through.

How upstream results are read: a result marked as an error whose text starts with
"rejected:" means nothing happened. Any other error, or no answer within the timeout, is
an unknown outcome, which the guard settles as the tool's contract allows.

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

from nottwice.core import Contract, Guard, Journal, Keyed, Receipt, Reply, SystemClock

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
    return Reply("ok", parsed if isinstance(parsed, dict) else {"text": text})


class McpTransport:
    """Lets the (synchronous) guard call the upstream server from a worker thread."""

    def __init__(self, session: ClientSession, timeout: float = 30.0) -> None:
        self.session = session
        self.timeout = timeout

    def send(self, tool: str, args: Mapping[str, Any]) -> Reply:
        try:
            result = anyio.from_thread.run(self._call, tool, dict(args))
        except TimeoutError:
            return Reply("timeout", detail=f"no answer within {self.timeout:.0f} seconds")
        except Exception as error:  # the call may or may not have reached the server
            return Reply("error", detail=f"{type(error).__name__}: {error}")
        return reply_from(result)

    async def _call(self, tool: str, args: dict[str, Any]) -> Any:
        with anyio.fail_after(self.timeout):
            return await self.session.call_tool(tool, args)


def hide_keys(tools: Sequence[Any], contracts: Mapping[str, Contract]) -> list[Any]:
    shown = []
    for tool in tools:
        contract = contracts.get(tool.name)
        if isinstance(contract, Keyed):
            schema = json.loads(json.dumps(tool.input_schema))
            schema.get("properties", {}).pop(contract.key_param, None)
            if contract.key_param in schema.get("required", []):
                schema["required"].remove(contract.key_param)
            tool = tool.model_copy(update={"input_schema": schema})
        shown.append(tool)
    return shown


def receipt_result(receipt: Receipt) -> types.CallToolResult:
    text = json.dumps(receipt.to_dict(), sort_keys=True, default=str)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)], is_error=receipt.status != "done"
    )


def serve(
    contracts_path: Path, command: Sequence[str], *, journal: Path, scope: str = "mcp"
) -> None:
    anyio.run(_main, contracts_path, list(command), journal, scope)


async def _main(contracts_path: Path, command: list[str], journal_path: Path, scope: str) -> None:
    contracts = load_contracts(contracts_path)
    upstream_params = StdioServerParameters(command=command[0], args=command[1:])
    async with (
        stdio_client(upstream_params) as (up_read, up_write),
        ClientSession(up_read, up_write) as upstream,
    ):
        await upstream.initialize()
        guard = Guard(
            journal=Journal(journal_path),
            transport=McpTransport(upstream),
            contracts=contracts,
            clock=SystemClock(),
            scope=scope,
            session=uuid.uuid4().hex,
        )
        lock = threading.Lock()
        turns = itertools.count(1)

        def guarded(name: str, args: dict[str, Any]) -> Receipt:
            with lock:  # the journal is used by one call at a time
                return guard.call(name, args, next(turns))

        def recover() -> None:
            with lock:
                guard.recover()

        await anyio.to_thread.run_sync(recover)

        async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
            listed = await upstream.list_tools(params=params)
            return types.ListToolsResult(tools=hide_keys(listed.tools, contracts))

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
