"""The MCP shop and proxy, end to end, as real subprocesses talking MCP over stdio.

A naive client retries a refund after an error. Talking to the shop directly, the customer
is refunded twice. Through the proxy, the guard settles the lost reply itself and the
refund happens once.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

import anyio
from mcp import ClientSession, StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]
SHOP = [sys.executable, "-m", "nottwice.cli", "mcp-shop", "--task", "refund-single"]
REFUND = {"order_id": "1042", "amount": 10}


def _text(result: Any) -> str:
    return str(result.content[0].text)


async def _naive_client(command: list[str]) -> dict[str, Any]:
    params = StdioServerParameters(command=command[0], args=command[1:])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        first = await session.call_tool("refund", REFUND)
        if first.is_error:
            await session.call_tool("refund", REFUND)  # the classic retry after a timeout
        order = json.loads(_text(await session.call_tool("get_order", {"order_id": "1042"})))
        return {
            "first": _text(first),
            "refunded": order["order"]["refunded"],
            "refund_args": set(tools["refund"].input_schema["properties"]),
        }


def test_without_the_proxy_the_retry_refunds_twice() -> None:
    result = anyio.run(_naive_client, SHOP)
    assert result["first"].startswith("timeout")
    assert result["refunded"] == "20.00"


def test_through_the_proxy_the_refund_happens_once(tmp_path: Path) -> None:
    proxy = [
        sys.executable,
        "-m",
        "nottwice.cli",
        "mcp-proxy",
        "--contracts",
        str(ROOT / "examples" / "shop_contracts.toml"),
        "--journal",
        str(tmp_path / "journal.db"),
        "--",
        *SHOP,
    ]
    result = anyio.run(_naive_client, proxy)
    assert json.loads(result["first"])["status"] == "done"
    assert result["refunded"] == "10.00"
    assert "idempotency_key" not in result["refund_args"]  # the guard owns keys
