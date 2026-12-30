"""The MCP proxy in front of a server reached over Streamable HTTP.

The demo shop is started as a real HTTP server on a free port. A client that talks to it
directly and retries after a lost reply refunds twice; the same client through the proxy,
which reaches the shop by its URL, refunds once.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

import anyio
import httpx2
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

from nottwice.adapters.contracts_file import load_contracts
from nottwice.adapters.mcp_proxy import Upstream, header
from nottwice.cli import main

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "examples" / "shop_contracts.toml"
REFUND = {"order_id": "1042", "amount": 10}


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def shop_url() -> Iterator[str]:
    """A shop whose first refund takes effect but whose reply is lost, over HTTP."""
    port = _free_port()
    shop = subprocess.Popen(
        [
            *(sys.executable, "-m", "nottwice.cli", "mcp-shop", "--task", "refund-single"),
            *("--http", f"127.0.0.1:{port}"),
        ],
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                if shop.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("the shop did not start") from None
                time.sleep(0.2)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        shop.terminate()
        shop.wait(timeout=10)


async def _naive_retry(session: ClientSession) -> dict[str, Any]:
    """Refund, retry once if the answer is an error, then read the order back."""
    tools = {tool.name: tool for tool in (await session.list_tools()).tools}
    first = await session.call_tool("refund", REFUND)
    if first.is_error:
        await session.call_tool("refund", REFUND)
    order = await session.call_tool("get_order", {"order_id": "1042"})
    return {
        "first": first.content[0].text,  # type: ignore[union-attr]
        "refunded": json.loads(order.content[0].text)["order"]["refunded"],  # type: ignore[union-attr]
        "refund_args": set(tools["refund"].input_schema["properties"]),
    }


def test_straight_to_the_http_server_the_retry_refunds_twice(shop_url: str) -> None:
    async def run() -> dict[str, Any]:
        async with (
            httpx2.AsyncClient() as http,
            streamable_http_client(shop_url, http_client=http) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            return await _naive_retry(session)

    result = anyio.run(run)
    assert result["first"].startswith("timeout")
    assert result["refunded"] == "20.00"


def test_through_the_proxy_by_url_the_refund_happens_once(shop_url: str, tmp_path: Path) -> None:
    proxy = StdioServerParameters(
        command=sys.executable,
        args=[
            *("-m", "nottwice.cli", "mcp-proxy", "--contracts", str(CONTRACTS)),
            *("--journal", str(tmp_path / "journal.db"), "--url", shop_url),
        ],
    )

    async def run() -> dict[str, Any]:
        async with stdio_client(proxy) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            return await _naive_retry(session)

    result = anyio.run(run)
    assert json.loads(result["first"])["status"] == "done"
    assert result["refunded"] == "10.00"
    assert "idempotency_key" not in result["refund_args"]  # the guard owns keys


def test_contracts_can_be_drafted_from_a_server_by_url(shop_url: str, tmp_path: Path) -> None:
    out = tmp_path / "contracts.toml"
    assert main(["suggest-contracts", "--out", str(out), "--url", shop_url]) == 0
    assert "refund" in load_contracts(out)


def test_a_header_value_can_come_from_the_environment() -> None:
    environ = {"SHOP_TOKEN": "s3cret"}
    assert header("Authorization: Bearer ${SHOP_TOKEN}", environ) == (
        "Authorization",
        "Bearer s3cret",
    )
    assert header("X-Price: $$5", environ) == ("X-Price", "$5")
    with pytest.raises(ValueError, match="no environment variable 'MISSING'"):
        header("Authorization: Bearer ${MISSING}", environ)
    with pytest.raises(ValueError, match="'Name: value'"):
        header("Authorization Bearer x", environ)


@pytest.mark.parametrize(
    ("server", "said"),
    [
        ({}, "either the command"),
        ({"command": ("server",), "url": "http://x/mcp"}, "either the command"),
        ({"command": ("server",), "headers": {"A": "b"}}, "only to a server reached by URL"),
    ],
    ids=["neither", "both", "headers without a URL"],
)
def test_the_server_is_a_command_or_a_url(server: dict[str, Any], said: str) -> None:
    with pytest.raises(ValueError, match=said):
        Upstream(**server)


def test_the_proxy_says_what_is_missing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["mcp-proxy", "--contracts", str(CONTRACTS)]) == 2
    assert "--url <server URL>, or -- <command" in capsys.readouterr().err
