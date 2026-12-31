"""The OpenAI Agents SDK retries an MCP call whose reply was lost: with and without NotTwice.

    uv sync --extra mcp
    uv run --with openai-agents python examples/openai_agents_mcp_retry.py

This is the setup reported in openai/openai-agents-python#6366: an MCP server with
`max_retry_attempts=3` and a refund tool whose first reply never comes (see the issue for
the original script; this one keeps its server and fake model). The refund has
already happened, so the SDK's retry refunds again. The issue was closed with a change to the
docs: retry behaviour is the same, and the advice is to check with the service before sending
again after a lost reply. The proxy does that for every tool that its contract describes.

No API key is needed: a fake model, served on this machine, asks for one refund.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
CONTRACT = """\
[tools.issue_refund]
kind = "blind"  # no idempotency key, and no way to look a refund up
identify = ["order_id", "amount"]
"""


def run_server() -> None:
    """The payment service: counts each refund it makes, and never answers the first."""
    try:
        from mcp.server.mcpserver import MCPServer  # mcp >= 2
    except ImportError:
        from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]
    mcp = MCPServer("payments")
    counter = Path(os.environ["REFUNDS"])

    @mcp.tool()
    async def issue_refund(order_id: str, amount: float) -> str:
        """Refund an order."""
        with counter.open("a") as made:
            made.write(f"{order_id} {amount}\n")
        n = len(counter.read_text().splitlines())
        if n == 1:
            await asyncio.sleep(3600)  # the refund is made, but its reply is lost
        return f"Refund issued for order {order_id}: {amount} (refund #{n})"

    mcp.run()


class FakeModel(BaseHTTPRequestHandler):
    """An OpenAI-compatible model that asks for one refund, then says it is done."""

    def log_message(self, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        answered = any(m.get("role") == "tool" for m in request.get("messages", []))
        if answered:
            message: dict[str, Any] = {"role": "assistant", "content": "Done."}
            finish = "stop"
        else:
            call = {"name": "issue_refund", "arguments": '{"order_id": "42", "amount": 129.99}'}
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": "call_1", "type": "function", "function": call}],
            }
            finish = "tool_calls"
        body = json.dumps(
            {
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                "model": "fake",
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


async def refund_once(command: list[str], refunds: Path) -> tuple[int, str]:
    """Run the agent against the MCP server that `command` starts. Returns how many refunds
    were made, and what the model was told."""
    from agents import Agent, OpenAIChatCompletionsModel, Runner, set_tracing_disabled
    from agents.mcp import MCPServerStdio
    from openai import AsyncOpenAI

    set_tracing_disabled(True)
    refunds.write_text("")
    http = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    client = AsyncOpenAI(
        api_key="fake", base_url=f"http://127.0.0.1:{http.server_port}/v1", max_retries=0
    )
    model = OpenAIChatCompletionsModel(model="fake", openai_client=client)
    params = {
        "command": command[0],
        "args": command[1:],
        "env": {**os.environ, "REFUNDS": str(refunds)},
    }
    told = ""
    async with MCPServerStdio(
        params=params,  # type: ignore[arg-type]
        # The issue used 2 seconds; any time shorter than the lost reply does the same. Ten
        # leaves room for the proxy to start its server first.
        client_session_timeout_seconds=10,
        max_retry_attempts=3,  # as in the SDK's docs
    ) as server:
        agent = Agent(
            name="support", instructions="Help the customer.", model=model, mcp_servers=[server]
        )
        try:
            result = await Runner.run(agent, "Refund order 42 for 129.99")
            told = " ".join(
                str(item.output) for item in result.new_items if hasattr(item, "output")
            )
        except Exception as error:
            told = f"the run failed: {type(error).__name__}"
    http.shutdown()
    return len(refunds.read_text().splitlines()), told


async def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        refunds = work / "refunds.txt"
        contracts = work / "contracts.toml"
        contracts.write_text(CONTRACT)
        server = [sys.executable, str(HERE), "server"]
        proxy = [
            *(sys.executable, "-m", "nottwice.cli", "mcp-proxy"),
            *("--contracts", str(contracts), "--journal", str(work / "journal.db")),
            *("--call-timeout", "3"),  # below the SDK's 10 seconds, so it gets the answer
            "--",
            *server,
        ]
        print("Without NotTwice: the SDK talks to the payment server directly")
        made, told = await refund_once(server, refunds)
        print(f"  refunds made: {made}")
        print(f"  the model was told: {told[:110]}\n")

        print("With NotTwice: the SDK talks to `nottwice mcp-proxy` in front of the same server")
        made_guarded, told = await refund_once(proxy, refunds)
        print(f"  refunds made: {made_guarded}")
        print(f"  the model was told: {told[:200]}")
    if made_guarded != 1:
        raise SystemExit("expected exactly one refund through the proxy")


if __name__ == "__main__":
    if sys.argv[1:] == ["server"]:
        run_server()
    else:
        asyncio.run(main())
