"""Draft a contracts file from the tools an MCP server lists.

MCP tools can carry hints such as readOnlyHint and idempotentHint. The specification says
clients must not trust them, so they never decide anything here. Every tool that may change
something is written as "blind", the one contract under which the guard never sends a request
twice. What a hint or an argument name suggests appears as a comment, for a person to check
and switch on.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

# Argument names that usually carry a request ID, and ones that usually hold free text.
KEY_NAMES = frozenset({"idempotencykey", "requestid", "clienttoken", "dedupkey"})
TEXT_NAMES = frozenset(
    {"subject", "body", "message", "text", "note", "notes", "description", "comment", "reason"}
    | {"title", "content"}
)

HEADER = """\
# Draft contracts for NotTwice. Check every line before using it: the hints quoted here come
# from the server and may be wrong.
#
# Every tool that may change something starts as "blind": after an unclear outcome the guard
# asks a person and never resends. Loosen a tool only when you know its server:
#   keyed    it ignores a repeated request ID (add key_param)
#   natural  doing it twice changes nothing
#   lookup   a read tool can find the result (add lookup_tool, lookup_args, settle_seconds)
"""


def _quote(value: str) -> str:
    """A TOML string. It also keeps a server's text from breaking out of a comment line."""
    return json.dumps(value, ensure_ascii=False)


def _table(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else _quote(name)


def _plain(name: str) -> str:
    return name.replace("_", "").replace("-", "").lower()


def _draft(name: str, schema: Mapping[str, Any], annotations: Any) -> list[str]:
    if getattr(annotations, "read_only_hint", None):
        return [
            f"# {_quote(name)}: says it only reads, so it is not guarded. Check that this is true."
        ]

    properties = [str(p) for p in schema.get("properties", {})]
    required = [str(p) for p in schema.get("required", [])] or properties
    keys = [p for p in properties if _plain(p) in KEY_NAMES]
    text = [p for p in required if _plain(p) in TEXT_NAMES]
    identify = [p for p in required if p not in keys and p not in text]
    identify = identify or [p for p in required if p not in keys]
    if not identify:
        return [
            f"# {_quote(name)}: has no argument that could identify an action, so it cannot be",
            "# guarded and passes straight through.",
        ]

    lines = [f"[tools.{_table(name)}]"]
    if getattr(annotations, "idempotent_hint", None):
        lines.append('# The server says repeating is harmless. If so: kind = "natural"')
    for key in keys:
        lines.append(f"# Has the argument {_quote(key)}. If the server ignores a repeated one:")
        lines.append(f'#   kind = "keyed" and key_param = {_quote(key)}')
    lines.append('kind = "blind"')
    lines.append(f"identify = [{', '.join(_quote(p) for p in identify)}]")
    left_out = [p for p in text if p not in identify]
    if left_out:
        lines.append(f"# Left out as free text: {', '.join(_quote(p) for p in left_out)}")
    return lines


def suggest_contracts(tools: Sequence[Any]) -> str:
    """A TOML draft for `tools`, each with a name, an input_schema and optional annotations."""
    blocks = [
        "\n".join(_draft(str(t.name), t.input_schema or {}, getattr(t, "annotations", None)))
        for t in tools
    ]
    return "\n\n".join([HEADER.rstrip("\n"), *blocks]) + "\n"
