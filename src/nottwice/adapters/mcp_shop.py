"""Serve one task's fake shop over MCP, for demos with real MCP clients.

    nottwice mcp-shop --task refund-then-email --lose-first-reply refund
    nottwice mcp-shop --http 127.0.0.1:8765      # Streamable HTTP at http://127.0.0.1:8765/mcp

Over stdio by default, or over Streamable HTTP with --http.

Real effects are printed to stderr as they happen. With --lose-first-reply, the first call
to that tool takes effect but reports a timeout, like a lost reply. Keyed tools accept an
optional idempotency_key; a repeated key never repeats the action. Errors that mean
"nothing happened" start with "rejected:".

Needs the optional extra: pip install "nottwice[mcp]".
"""

from __future__ import annotations

import copy
import json
import sys
import time
from typing import Any

import anyio
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from nottwice.bench.task import load_tasks
from nottwice.sim import catalog
from nottwice.sim.clock import SimClock
from nottwice.sim.faults import FaultPlan
from nottwice.sim.ledger import Effect, Ledger
from nottwice.sim.network import NetReply, Network
from nottwice.sim.shop import Shop

KEY_PARAM = {
    "type": "string",
    "description": "Optional. A request ID: repeating the same key never repeats the action.",
}


def shop_tools() -> list[types.Tool]:
    tools = []
    for spec in catalog.TOOLS:
        schema = copy.deepcopy(spec["parameters"])
        if spec["name"] in catalog.KEYED_TOOLS:
            schema["properties"]["idempotency_key"] = dict(KEY_PARAM)
        name = spec["name"]
        hints = types.ToolAnnotations(
            read_only_hint=name in catalog.READ_TOOLS,
            idempotent_hint=name in ("set_address", "cancel_order"),
        )
        tools.append(
            types.Tool(
                name=name,
                description=spec["description"],
                input_schema=schema,
                annotations=hints,
            )
        )
    return tools


def to_result(reply: NetReply) -> types.CallToolResult:
    if reply.status == "ok":
        text, failed = json.dumps(reply.payload, sort_keys=True), False
    elif reply.status == "rejected":
        text, failed = f"rejected: {reply.detail}", True
    else:
        text, failed = f"{reply.status}: {reply.detail}", True
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)], is_error=failed
    )


def serve(
    task_id: str, lose_first_reply: str | None = None, http: tuple[str, int] | None = None
) -> None:
    """`http` is the host and port to listen on; without it, the shop speaks over stdio."""
    anyio.run(_main, task_id, lose_first_reply, http)


async def _main(task_id: str, lose_first_reply: str | None, http: tuple[str, int] | None) -> None:
    task = load_tasks(include_held_out=True)[task_id]
    clock = SimClock()
    started = time.monotonic()

    def on_effect(effect: Effect) -> None:
        fields = ", ".join(f"{k}={v}" for k, v in effect.fields)
        print(f"EFFECT {effect.tool} {fields}", file=sys.stderr, flush=True)

    shop = Shop(task.setup, clock, Ledger(on_effect))
    plan = FaultPlan("F2", "reply_lost", lose_first_reply, 1) if lose_first_reply else None
    network = Network(shop, clock, plan)
    tools = shop_tools()

    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def call_tool(ctx: Any, params: Any) -> types.CallToolResult:
        clock.advance_to(time.monotonic() - started)
        return to_result(network.send(params.name, dict(params.arguments or {})))

    server: Server[Any] = Server("nottwice-shop", on_list_tools=list_tools, on_call_tool=call_tool)
    print(f"shop for task {task.id}: {task.prompt}", file=sys.stderr, flush=True)
    if http is None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
        return
    import uvicorn  # comes with the mcp package

    host, port = http
    app = server.streamable_http_app(host=host)
    print(f"listening on http://{host}:{port}/mcp", file=sys.stderr, flush=True)
    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    await uvicorn.Server(config).serve()
