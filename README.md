# NotTwice

[![ci](https://github.com/Muskanpandey0304/NotTwice/actions/workflows/ci.yml/badge.svg)](https://github.com/Muskanpandey0304/NotTwice/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow.svg)](https://github.com/Muskanpandey0304/NotTwice/blob/main/LICENSE)
[![PyPI](https://img.shields.io/pypi/v/nottwice)](https://pypi.org/project/nottwice/)
![Python 3.11 to 3.14](https://img.shields.io/badge/python-3.11%20to%203.14-blue)
![Guard dependencies: none](https://img.shields.io/badge/guard%20dependencies-none-brightgreen)
[![Run inspector](https://img.shields.io/badge/run%20inspector-live-brightgreen)](https://muskanpandey0304.github.io/NotTwice/)

**Stop your AI agent from refunding, emailing or charging twice when a tool call times out.**

An agent asks a tool to refund an order, and the call times out. The refund may not have happened, may have happened with the reply lost, or may still be on its way. All three look the same. Retry, and the customer may be refunded twice; give up, and they may get nothing. NotTwice sits between the agent and its tools, records every action before it is sent, and settles an unclear outcome in the way that is safe for that tool.

- **Drop-in:** wrap your Python functions, replace LangGraph's `ToolNode`, or put it in front of any MCP server with no change to the client or the server.
- **No dependencies:** the guard is standard-library Python, with a SQLite journal that survives crashes.
- **Tells a retry from a wanted repeat:** "retry after a timeout" is caught, while "give two credits of 10" still gives two.
- **Asks a person when it cannot tell,** and can alert them in Slack or any webhook. Secrets such as card numbers can be kept out of the journal, and old records pruned.
- **Measured, not just claimed:** tested on a local 7B model over 950 runs planned in advance, with the failures reported too.

## See it

**[Open the run inspector](https://muskanpandey0304.github.io/NotTwice/)**: pick a task and a fault, and see the same run with and without the guard, side by side. Or in the terminal, with no model and no GPU (`nottwice demo`):

```
=== S2 blind retries, fault F2 ===
  t=     2.0s  model    calls refund(order_id=1043, amount=15)
  t=     2.1s  network  request q1 refund  [fault: reply_lost]
  t=     2.1s  LEDGER   EFFECT refund amount_cents=1500, order_id=1043
  t=    12.2s  network  reply q1: timeout
  t=    13.2s  harness  harness retries refund (attempt 2)
  t=    13.3s  LEDGER   EFFECT refund amount_cents=1500, order_id=1043      <- refunded twice
  ...
  t=      end  grade    OUTCOME duplicate flags=false_done

=== S5 guard, full, fault F2 ===
  t=     2.0s  guard    new refund occurrence 1
  t=     2.0s  guard    commits action as SENDING before sending
  t=     2.1s  network  request q1 refund  [fault: reply_lost]
  t=     2.1s  LEDGER   EFFECT refund amount_cents=1500, order_id=1043
  t=    12.2s  guard    sending -> unknown  (timeout: no reply within 10 seconds)
  t=    14.2s  guard    unknown -> sending  (retry)                       <- same key: the server ignores it
  t=    14.4s  guard    sending -> done
  ...
  t=      end  grade    OUTCOME exactly_once
```

## Install

```
pip install nottwice
```

The guard needs nothing else. For the LangGraph node or the MCP proxy, install `"nottwice[langgraph]"` or `"nottwice[mcp]"`. To work on NotTwice itself, clone the repo and run `uv sync`.

## Use it

```python
from nottwice import Keyed
from nottwice.adapters.functions import GuardedTools

tools = GuardedTools("nottwice.db")


@tools.guarded(Keyed(identify=("order_id", "amount")))
def refund(order_id, amount, idempotency_key): ...


tools.recover()  # settle anything a crash left unfinished
receipt = tools.call("refund", {"order_id": "1042", "amount": 10})
print(receipt.status)  # done, not_done or needs_human

report = tools.report("done")  # check the agent's own "done" against the journal
print(report.status, report.unresolved)
```

**With LangGraph**, in place of `ToolNode`:

```python
from nottwice.adapters.langgraph_node import guarded_tool_node, tool_schemas

model = chat_model.bind_tools(tool_schemas(tools))
graph.add_node("tools", guarded_tool_node(tools))
```

**In front of any MCP server:**

```
nottwice suggest-contracts --out contracts.toml -- <command that starts the MCP server>
nottwice mcp-proxy --contracts contracts.toml -- <command that starts the MCP server>
nottwice mcp-proxy --contracts contracts.toml --url https://example.com/mcp   # a remote server
```

The first command drafts a contracts file for you to check; the second runs the proxy in front of a local server, and the third in front of a remote one over Streamable HTTP (add `--header "Authorization: Bearer ${TOKEN}"` if it needs one). Add `--listen 127.0.0.1:8800` for clients that connect to MCP servers by URL.

It works with the OpenAI Agents SDK, whose MCP retry can refund twice after a lost reply ([#6366](https://github.com/openai/openai-agents-python/issues/6366)): `uv run --with openai-agents python examples/openai_agents_mcp_retry.py` shows two refunds without the proxy and one with it, no API key needed. The [guide](https://github.com/Muskanpandey0304/NotTwice/blob/main/docs/GUIDE.md) covers async tools, call IDs, restarts, several processes sharing a journal, and what happens when an action needs a person.

## How it works

```mermaid
flowchart LR
    A[Agent calls a tool] --> G{Guard: new action<br/>or retry?}
    G -- retry of a call<br/>never answered --> P[Answer from the journal,<br/>send nothing]
    G -- new action --> J[(Journal: commit<br/>before sending)]
    J --> T[Tool]
    T -- ok or rejected --> R[Receipt: done or not_done]
    T -- timeout or error --> C{The tool's contract}
    C -- Keyed --> K[Retry with the same key]
    C -- Lookup --> L[Wait, then look it up]
    C -- Blind --> H[Ask a person]
```

Each tool gets a contract that says what is safe after an unclear outcome:

| Kind | The tool... | So after a timeout the guard... |
|---|---|---|
| `Keyed` | ignores a repeated idempotency key | retries with the same key |
| `Lookup` | can be checked with a read tool | waits, looks it up, and asks a person if it finds nothing |
| `Blind` | has no key and no lookup | asks a person |
| `Natural` | changes nothing when done twice | retries |

A call counts as a retry only if this agent session has not yet been told that the earlier one was done. That one rule is what tells "retry after a timeout" apart from "do it twice on purpose". When the agent finishes, its claimed status is checked against the journal, so a model cannot report "done" over an action whose outcome is unknown.

## Results

On a local `qwen2.5:7b` model through Ollama, over 950 runs (19 tasks, with no fault and with each of four common ones), with the analysis [written down before the runs](https://github.com/Muskanpandey0304/NotTwice/blob/main/docs/PREREGISTRATION.md):

| Strategy | Ended safely | Harm | Duplicates |
|---|---|---|---|
| Plain agent | 44% | 26% | 9% |
| Blind retries | 41% | 59% | 41% |
| Request keys only | 57% | 23% | 6% |
| **NotTwice guard** | **92%** | **7%** | **2%** |

*Safe* means the action happened exactly once, or the agent correctly asked a person. The guard beat each of the others in paired tests (all p < 1e-17), using about as many model calls.

On tasks held back until the end, the gap was smaller and not significant (90% against 82%). That led to the current default, which removed the remaining duplicates at the price of asking a person more often. Every experiment, including what did not work, is in [docs/RESULTS.md](https://github.com/Muskanpandey0304/NotTwice/blob/main/docs/RESULTS.md).

## Documentation

- [Guide](https://github.com/Muskanpandey0304/NotTwice/blob/main/docs/GUIDE.md): using the guard, contracts, LangGraph, the MCP proxy, and the limits
- [Results](https://github.com/Muskanpandey0304/NotTwice/blob/main/docs/RESULTS.md): every experiment, table and caveat, and how the guard is tested
- [Architecture](https://github.com/Muskanpandey0304/NotTwice/blob/main/docs/ARCHITECTURE.md): how it works, and why
- [Decision records](https://github.com/Muskanpandey0304/NotTwice/tree/main/docs/adr/): each design decision, with the problem that forced it
- [Pre-registration](https://github.com/Muskanpandey0304/NotTwice/blob/main/docs/PREREGISTRATION.md) and [follow-up plan](https://github.com/Muskanpandey0304/NotTwice/blob/main/docs/FOLLOWUP.md)

## Try the lab

The repo also holds the lab the results come from: a simulated shop with 8 tools, 9 fault types, a simulated clock, 32 tasks, 11 strategies, and a grader that reads what really happened (no LLM judge).

```
uv run nottwice demo                       # the comparison above
uv run nottwice grid                       # every strategy, fault and task, scripted, in seconds
uv run nottwice check-ollama qwen2.5:7b    # one task on your own local model
```

## What's next

Help is welcome with any of these:

- Adapters for more agent frameworks
- Runs on more models, and against real services with real delays

See [CONTRIBUTING](https://github.com/Muskanpandey0304/NotTwice/blob/main/docs/CONTRIBUTING.md). If NotTwice is useful to you, a star helps other people find it.

## Cite

If you use NotTwice or its results in your work, GitHub gives a citation under "Cite this repository".

## License

MIT. See [LICENSE](https://github.com/Muskanpandey0304/NotTwice/blob/main/LICENSE).
