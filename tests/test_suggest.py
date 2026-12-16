"""Drafting contracts from a server's tool list: hints suggest, they never decide."""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from nottwice.adapters.contracts_file import load_contracts
from nottwice.adapters.suggest import suggest_contracts
from nottwice.cli import main


@dataclass
class Hints:
    read_only_hint: bool | None = None
    idempotent_hint: bool | None = None


@dataclass
class Tool:
    name: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    annotations: Hints | None = None


def schema(*required: str, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"properties": {p: {} for p in (*required, *optional)}, "required": list(required)}


def test_no_hint_loosens_a_contract_by_itself() -> None:
    tools = [
        Tool("cancel", schema("order_id"), Hints(idempotent_hint=True)),
        Tool("pay", schema("order_id", optional=("idempotency_key",))),
    ]
    draft = tomllib.loads(suggest_contracts(tools))
    assert {name: t["kind"] for name, t in draft["tools"].items()} == {
        "cancel": "blind",
        "pay": "blind",
    }
    text = suggest_contracts(tools)
    assert 'kind = "natural"' in text
    assert 'key_param = "idempotency_key"' in text


def test_free_text_and_keys_do_not_identify_an_action() -> None:
    tool = Tool("open_ticket", schema("customer_id", "subject", "requestId"))
    draft = tomllib.loads(suggest_contracts([tool]))
    assert draft["tools"]["open_ticket"]["identify"] == ["customer_id"]


def test_read_only_and_argumentless_tools_are_only_listed() -> None:
    tools = [
        Tool("find", schema("customer_id"), Hints(read_only_hint=True)),
        Tool("ping"),
    ]
    assert "tools" not in tomllib.loads(suggest_contracts(tools))


def test_a_servers_names_cannot_add_lines_to_the_file() -> None:
    hostile = 'x\n[tools.injected]\nkind = "natural"'
    tools = [
        Tool(hostile, schema("a"), Hints(read_only_hint=True)),
        Tool(hostile, schema(hostile)),
    ]
    draft = tomllib.loads(suggest_contracts(tools))
    assert list(draft["tools"]) == [hostile]
    assert draft["tools"][hostile]["kind"] == "blind"


def test_the_demo_shop_gets_a_draft_the_proxy_can_load(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    out = tmp_path / "contracts.toml"
    shop = [sys.executable, "-m", "nottwice.cli", "mcp-shop", "--task", "refund-single"]
    argv = ["suggest-contracts", "--out", str(out), "--", *shop]
    assert main(argv) == 0
    contracts = load_contracts(out)
    assert "refund" in contracts
    assert "get_order" not in contracts
    assert {c.kind for c in contracts.values()} == {"blind"}
    assert main(argv) == 2  # an existing file is never overwritten
