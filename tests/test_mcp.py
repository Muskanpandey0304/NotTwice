"""The MCP shop and proxy, end to end, as real subprocesses talking MCP over stdio.

A naive client retries a refund after an error. Talking to the shop directly, the customer
is refunded twice. Through the proxy, the guard settles the lost reply itself and the
refund happens once. The last tests put the proxy in front of an ordinary typed server,
and have a client give up on a slow call.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("mcp")

import anyio
from mcp import Client, ClientSession, MCPError, StdioServerParameters, stdio_client

from nottwice import Keyed, Lookup, Natural
from nottwice.adapters.contracts_file import contract_from, load_contracts
from nottwice.adapters.mcp_proxy import number_arguments, refusal_of, reply_from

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


def _typed_proxy(tmp_path: Path, delay: float = 0.0) -> tuple[StdioServerParameters, Path]:
    """The proxy in front of the typed server, and the file that server logs refunds in."""
    log, contracts = tmp_path / "refunds.txt", tmp_path / "contracts.toml"
    contracts.write_text('[tools.refund]\nkind = "blind"\nidentify = ["order_id", "amount"]\n')
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            *("-m", "nottwice.cli", "mcp-proxy", "--contracts", str(contracts)),
            *("--journal", str(tmp_path / "journal.db"), "--"),
            *(sys.executable, str(ROOT / "tests" / "typed_server.py"), str(log), str(delay)),
        ],
    )
    return params, log


async def _refund_through_proxy(
    tmp_path: Path, delay: float, patience: list[float]
) -> tuple[list[Any], dict[str, Any], str]:
    """Call `refund` once for each entry of `patience`, the seconds the client waits for an
    answer. Returns the answers (None where the client gave up), the tools as listed, and the
    server's log of refunds made."""
    params, log = _typed_proxy(tmp_path, delay)
    answers: list[Any] = []
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        for seconds in patience:
            try:
                answers.append(
                    await session.call_tool("refund", REFUND, read_timeout_seconds=seconds)
                )
            except MCPError:
                answers.append(None)
        answers.append(await session.call_tool("get_order", {"order_id": "1042"}))
    return answers, tools, log.read_text()


def test_a_guarded_call_to_a_typed_server_is_answered(tmp_path: Path) -> None:
    (first, read), tools, log = anyio.run(_refund_through_proxy, tmp_path, 0.0, [30.0])
    assert json.loads(_text(first))["status"] == "done"
    assert log == "1042 10\n"
    # A receipt is not the tool's own output, so the guarded tool must not promise that.
    assert tools["refund"].output_schema is None
    # Tools the guard does not handle pass through unchanged.
    assert tools["get_order"].output_schema is not None
    assert read.structured_content == {"order_id": "1042"}


def test_a_client_that_gives_up_and_tries_again_refunds_once(tmp_path: Path) -> None:
    (first, second, _), _, log = anyio.run(_refund_through_proxy, tmp_path, 1.5, [0.5, 30.0])
    assert first is None
    receipt = json.loads(_text(second))
    assert receipt["status"] == "done"
    assert receipt["occurrence"] == 1  # the same action, not a second one
    assert log == "1042 10\n"


def test_a_client_of_the_newer_protocol_is_served(tmp_path: Path) -> None:
    # The OpenAI Agents SDK, among others, speaks MCP 2026-07-28. The proxy must not pass that
    # client's request details on to a server it reached with the older handshake.
    params, log = _typed_proxy(tmp_path, 0.0)

    async def run() -> tuple[list[str], Any]:
        async with Client(params) as client:  # negotiates the newest protocol it can
            tools = [tool.name for tool in (await client.list_tools()).tools]
            return tools, await client.call_tool("refund", REFUND)

    tools, answer = anyio.run(run)
    assert "refund" in tools
    assert json.loads(_text(answer))["status"] == "done"
    assert log.read_text() == "1042 10\n"


def test_the_server_gets_the_proxy_environment(tmp_path: Path) -> None:
    # A token set for the proxy in a client's settings is meant for the server behind it.
    params, log = _typed_proxy(tmp_path, 0.0)
    args = list(params.args)
    args[args.index(str(log))] = "-"  # the server reads its log file from REFUND_LOG
    params = StdioServerParameters(
        command=params.command, args=args, env={**os.environ, "REFUND_LOG": str(log)}
    )

    async def run() -> Any:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            return await session.call_tool("refund", REFUND)

    assert json.loads(_text(anyio.run(run)))["status"] == "done"
    assert log.read_text() == "1042 10\n"


def test_a_call_the_server_would_refuse_is_not_sent(tmp_path: Path) -> None:
    async def client(params: StdioServerParameters) -> list[dict[str, Any]]:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            short = await session.call_tool("refund", {"order_id": "1042"})
            full = await session.call_tool("refund", REFUND)
            return [json.loads(_text(short)), json.loads(_text(full))]

    params, log = _typed_proxy(tmp_path)
    short, full = anyio.run(client, params)
    assert short["status"] == "not_done"  # not "needs_human": nothing was sent
    assert "amount" in short["note"]
    assert full["status"] == "done"
    assert log.read_text() == "1042 10\n"


def test_the_proxy_knows_from_the_schema_which_arguments_are_numbers(tmp_path: Path) -> None:
    async def client(params: StdioServerParameters) -> dict[str, Any]:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            with pytest.raises(MCPError):
                await session.call_tool("refund", REFUND, read_timeout_seconds=0.5)
            again = await session.call_tool("refund", {**REFUND, "amount": "10.00"})
            return dict(json.loads(_text(again)))

    params, log = _typed_proxy(tmp_path, 1.5)
    receipt = anyio.run(client, params)
    assert (receipt["status"], receipt["occurrence"]) == ("done", 1)
    assert log.read_text() == "1042 10\n"


async def _refund_once(command: list[str]) -> str:
    """One refund through `command`, then what the shop says has been refunded."""
    params = StdioServerParameters(command=command[0], args=command[1:])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        await session.call_tool("refund", REFUND)
        order = json.loads(_text(await session.call_tool("get_order", {"order_id": "1042"})))
        return str(order["order"]["refunded"])


@pytest.mark.parametrize(("task", "second_run"), [([], "10.00"), (["--task", "ticket-7"], "0.00")])
def test_a_later_proxy_run_replays_only_the_same_task(
    tmp_path: Path, task: list[str], second_run: str
) -> None:
    contracts = str(ROOT / "examples" / "shop_contracts.toml")
    proxy = [
        *(sys.executable, "-m", "nottwice.cli", "mcp-proxy", "--contracts", contracts),
        *("--journal", str(tmp_path / "journal.db"), *task, "--", *SHOP),
    ]
    # Each run starts a new shop, so the figure is what that run really did.
    assert anyio.run(_refund_once, proxy) == "10.00"
    assert anyio.run(_refund_once, proxy) == second_run


def test_a_bare_json_list_from_a_server_stays_a_list() -> None:
    answer = SimpleNamespace(
        content=[SimpleNamespace(type="text", text='[{"id": "T-1"}]')],
        is_error=False,
        structured_content=None,
    )
    assert reply_from(answer).payload == {"result": [{"id": "T-1"}]}


def test_only_arguments_the_schema_calls_numbers_are_read_as_numbers() -> None:
    properties = {
        "a": {"type": "number"},
        "b": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
        "c": {"type": ["number", "null"]},
        "d": {"type": "string"},
        "e": {"anyOf": [{"type": "number"}, {"type": "string"}]},
        "f": True,  # valid JSON Schema too
    }
    assert number_arguments({"properties": properties}) == {"a", "b", "c"}


def test_unknown_arguments_are_refused_only_where_the_schema_allows_no_others() -> None:
    schema = {"properties": {"a": {}}, "required": ["a"]}
    assert refusal_of(schema, {"a": 1, "b": 2}) is None
    assert "b" in str(refusal_of({**schema, "additionalProperties": False}, {"a": 1, "b": 2}))


@pytest.mark.parametrize(
    "mistake", [{"item_fields": {"subject": "title"}}, {"numbers": ["amout"]}, {"kind": "x"}]
)
def test_a_mistake_in_a_contracts_file_names_the_tool(mistake: dict[str, Any]) -> None:
    raw = {"kind": "lookup", "identify": ["amount"], "lookup_tool": "f", "settle_seconds": 5}
    with pytest.raises(ValueError, match=r"^tool create: "):
        contract_from("create", raw | mistake)


def test_a_misspelt_setting_is_refused_and_the_right_one_suggested() -> None:
    raw = {"kind": "lookup", "identify": ["a"], "lookup_tool": "f", "settle_seconds": 5}
    with pytest.raises(ValueError, match=r"'as_of_feild'.*did you mean 'as_of_field'"):
        contract_from("create", raw | {"as_of_feild": "as_of"})
    with pytest.raises(ValueError, match="not a setting of a keyed contract"):
        contract_from("refund", {"kind": "keyed", "identify": ["a"], "settle_seconds": 5})


def test_every_setting_of_a_contract_is_read_from_the_file() -> None:
    keyed = contract_from(
        "refund", {"kind": "keyed", "identify": ["a"], "max_attempts": 1, "backoff_seconds": 30}
    )
    assert isinstance(keyed, Keyed)
    assert (keyed.max_attempts, keyed.backoff_seconds) == (1, 30.0)
    natural = contract_from("cancel", {"kind": "natural", "identify": ["a"], "max_attempts": 2})
    assert isinstance(natural, Natural)
    assert natural.max_attempts == 2
    lookup = contract_from(
        "create",
        {
            "kind": "lookup",
            "identify": ["a"],
            "lookup_tool": "f",
            "settle_seconds": 5,
            "max_attempts": 3,
            "clock_skew_seconds": 1,
        },
    )
    assert isinstance(lookup, Lookup)
    assert (lookup.max_attempts, lookup.clock_skew_seconds, lookup.lookup_args) == (3, 1.0, ())


@pytest.mark.parametrize(
    ("setting", "said"),
    [
        ({"settle_seconds": "60"}, "must be a number"),
        ({"max_looks": 2.5}, "must be a whole number"),
        ({"lookup_args": "customer_id"}, "must be a list of names"),
        ({"on_not_found": "retry"}, "must be 'ask' or 'resend'"),
        ({"settle_seconds": True}, "must be a number"),
    ],
)
def test_a_setting_of_the_wrong_type_is_refused(setting: dict[str, Any], said: str) -> None:
    raw = {"kind": "lookup", "identify": ["a"], "lookup_tool": "f", "settle_seconds": 5}
    with pytest.raises(ValueError, match=said):
        contract_from("create", raw | setting)


def test_a_required_setting_left_out_is_named() -> None:
    with pytest.raises(ValueError, match="'settle_seconds' is missing"):
        contract_from("create", {"kind": "lookup", "identify": ["a"], "lookup_tool": "f"})


def test_the_example_contracts_file_still_loads() -> None:
    contracts = load_contracts(ROOT / "examples" / "shop_contracts.toml")
    assert set(contracts) >= {"refund", "create_ticket", "send_sms", "set_address"}


def test_the_proxy_carries_out_refunds_of_different_orders_at_the_same_time(
    tmp_path: Path,
) -> None:
    params, log = _typed_proxy(tmp_path, delay=1.5)

    async def client() -> float:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            started = time.monotonic()
            async with anyio.create_task_group() as group:
                for order in ("1042", "1043"):
                    group.start_soon(session.call_tool, "refund", {"order_id": order, "amount": 10})
            return time.monotonic() - started

    took = anyio.run(client)
    assert took < 2.7  # one after the other would take at least 3 seconds
    assert sorted(log.read_text().splitlines()) == ["1042 10", "1043 10"]
