# Guide

How to put NotTwice in front of your own tools: contracts, what the guard needs from you, and what it cannot do. The [README](../README.md) has the short version; [ARCHITECTURE.md](ARCHITECTURE.md) explains how it works inside.

## Contracts: the four kinds of tool

A contract tells the guard what it may do when it cannot tell whether a call worked.

| Kind | The tool... | After an unclear outcome the guard... | Example |
|---|---|---|---|
| `Keyed` | ignores a repeated idempotency key | retries with the same key | refunds and payments (Stripe-style keys) |
| `Lookup` | has no key, but its effect can be found with a read tool | waits the settle time and looks it up; if it is not there, asks a person, unless the service can prove a late request will not run | tickets, emails |
| `Blind` | has no key and no lookup | asks a person | SMS, most webhooks |
| `Natural` | changes nothing when done twice | retries | setting an address, cancelling an order |

Every contract names the arguments that identify an action (`identify`). Free text such as a message body is left out, because models reword it between attempts.

## Use the guard in your own agent

```python
from nottwice import Keyed
from nottwice.adapters.functions import GuardedTools

tools = GuardedTools("nottwice.db")


@tools.guarded(Keyed(identify=("order_id", "amount")))
def refund(order_id, amount, idempotency_key): ...


tools.recover()  # settle anything a crash left unfinished
receipt = tools.call("refund", {"order_id": "1042", "amount": 10})
print(receipt.status)  # done, not_done or needs_human

report = tools.report("done")  # what the agent claims when it finishes
print(report.status, report.unresolved)  # needs_human while anything is open
```

Tools may be `async def`. From async code, use `receipt = await tools.acall(...)` and `await tools.arecover()`: your tools run on your event loop, and the guard's waiting does not block it. Outside an event loop, `call` runs async tools too. Calls for one action take turns, so two identical calls are never sent at once; calls for other actions run at the same time, from several threads or tasks. Your tools can therefore be called in parallel, for different actions.

Several processes may share one journal file. An action one of them is still carrying out belongs to it: another process's `recover()` leaves it alone, and a call for it there is told to wait and sends nothing. Only what a process left when it ended is recovered. The journal keeps a lock file per process in a `.workers` folder beside it, so keep it on a local disk.

A `GuardedTools` holds the journal file, a lock file beside it and a few threads. Call `tools.close()` when you are done with it, or use it in a block: `with GuardedTools("nottwice.db") as tools:`. One per process is enough; do not make one per request.

A call with arguments the function cannot take, such as a name it does not have or a required one left out, is not made: the receipt says `not_done` and why, so the model can correct it.

Arguments are recorded in the journal and sent from there, so they reach your tool as given, also on a resend after a crash: JSON values, and `Decimal`, `datetime`, `date`, `time`, `UUID`, `bytes`, tuples and sets. A call with any other kind of value raises `TypeError` before anything is sent.

If your framework gives each tool call an ID, pass it: `tools.call(name, args, call_id=...)`. A step that the framework runs again is then answered from the first time, and nothing is sent twice. An ID must never be used for a second request, not even in a later run: if your model numbers its calls afresh in every reply (`call_0`), put the reply's ID in front.

The arguments named in `identify` decide whether two calls ask for the same thing. Their values must match exactly, apart from spaces and `10` against `10.0`, so account `00123` is not account `123`. Where your service treats two ways of writing as one, add `numbers=(...)` or `ignore_case=(...)` to the contract. Arguments annotated as numbers get `numbers` by themselves.

When a `Lookup` tool finds nothing after an unclear outcome, the receipt is `needs_human`. If your service guarantees that a late request can no longer run, set `on_not_found="resend"` in the contract. If it can also enforce that itself, give the contract `ref_param`, `expiry_param` and `expires_after`: the guard then sends a reference and a deadline, and resends on its own. If the lookup reply says how recent it is, name that field in `as_of_field`, so a lagging answer is not taken as proof.

A lookup should answer with a list under `items`, each with the identifying fields and a `created_at` time. Describe other shapes in the contract, for example `items_field="data.tickets"`, `time_field="createdAt"` or `item_fields={"customer_id": "owner.id"}`. Times may be seconds or milliseconds since 1970, or ISO 8601 text with a time zone. A reply the guard cannot read is never taken as "not found": a person decides.

### Keep secrets out of the journal

The journal keeps every argument it sends, so that it can send an action again after a crash. Name the arguments it must not keep in `redact`, for example `Keyed(identify=("order", "amount"), redact=("card",))`, or `redact = ["card"]` in a contracts file. They are sent as given, but only your program remembers them, and only until the action is done or failed; the journal shows `<redacted>`. If the action has to be sent again after they are gone, for example after a crash, a person is asked instead, unless the agent calls again with them. An argument in `identify` or `lookup_args` cannot be redacted, because the guard reads those back from the journal.

A tool's reply is kept too, and given again to a retry. Name reply fields to keep out of the journal in `redact_result`, with a dot to go one level down: `redact_result=("card.token",)`. The call that got the reply sees them in its receipt; an answer given later from the journal shows `<redacted>` there.

A new journal file is readable only by the user who made it, on Linux and macOS. On Windows it gets the permissions of its folder.

### When it needs a person

A `needs_human` action stays open until someone says what really happened:

```
uv run nottwice unresolved --journal nottwice.db
uv run nottwice resolve <id> --done        # or --not-done
```

From your code: `tools.unresolved()` and `tools.resolve(receipt.action_id, happened=True)`. After "done", the agent is told it was done and nothing is sent. After "not done", its next call sends it. Both commands work for the MCP proxy's journal too.

To be told straight away, give a hook. It is called once each time an action starts to wait for a person, with an `Alert` that names the action by its identifying arguments only, says why, and gives the `resolve` command:

```python
import os

from nottwice.adapters.alerts import webhook

tools = GuardedTools("nottwice.db", on_needs_human=webhook(os.environ["ALERT_URL"]))
```

`webhook` posts the alert as JSON with a `text` field, which a Slack incoming webhook shows as the message. It sends in the background, and if it fails it logs a warning: the action is in the journal either way. Any function that takes an `Alert` works too; one that raises is reported as a `guard.alert_failed` event and does not stop the call. The MCP proxy takes `--alert-url URL`, with `${NAME}` read from the environment, and `--alert-header 'Name: value'`.

### Logging

`log_events()` turns the guard's events into Python log records, so they reach whatever your logging already sends to:

```python
import logging

from nottwice.adapters.logs import log_events

logging.basicConfig(level=logging.INFO)
tools = GuardedTools("nottwice.db", on_event=log_events())
```

Every decision, unclear outcome and result is logged at INFO, and an action that needs a person at WARNING, as is an agent's final answer that the journal corrected. Each record carries the event's fields as attributes named `nottwice.event`, `nottwice.action_id` and so on, which a JSON formatter or OpenTelemetry's logging handler exports as they are. The MCP proxy logs to stderr with `--log info` (or `warning`, `debug`).

### Keeping the journal small

The journal keeps every action until you delete it. To delete those that are done or failed and have not changed for 30 days:

```
uv run nottwice prune --older-than 30 --journal nottwice.db --dry-run   # count them first
uv run nottwice prune --older-than 30 --journal nottwice.db
```

Actions that are unfinished or wait for a person are always kept. A deleted action is forgotten: if an agent asks for it again, it is a new request and is carried out. So choose a time longer than any of your tasks runs or retries. A later action never gets a deleted one's key, so a server does not mistake it for the old request. It is safe to run while your program runs.

### Across runs

The journal outlives your program, so the guard has to know whether a later run is the same task again or a new request that looks alike.

- **Name the task** if it can be restarted, for example `GuardedTools("nottwice.db", task="ticket-123")`. A restart then does not repeat what the task already did.
- **Without a name**, each run stands on its own. An action that an earlier run was told was done is carried out again when asked for. An action whose result never reached the agent, or is still unknown, is not.

### With LangGraph

LangGraph runs a node again after an interrupt, on a retry and when a stopped run is resumed, so a tool in it can run twice. Its [documentation](https://docs.langchain.com/oss/python/langgraph/interrupts) asks for side effects that are safe to repeat. `guarded_tool_node` takes the place of `ToolNode` and provides that (`uv sync --extra langgraph`):

```python
from nottwice.adapters.langgraph_node import guarded_tool_node, tool_schemas

model = chat_model.bind_tools(tool_schemas(tools))  # without the arguments the guard fills in
graph.add_node("tools", guarded_tool_node(tools))
```

`uv run python examples/langgraph_refund.py` shows the difference without a model: LangGraph retries a step, a plain `ToolNode` refunds twice and the guarded node once.

Each call is known by the thread (in a graph without one, the task), the model's message and the call's own ID, and a re-run keeps all three. Ask for approval in a node before this one, not inside a guarded tool. Going back to a checkpoint from before the model's reply asks the model again, and what it asks then is a new request.

### In front of an MCP server

With no change to the client or the server (`uv sync --extra mcp`):

```
uv run nottwice mcp-proxy --contracts examples/shop_contracts.toml -- <command that starts the MCP server>
```

For a remote server, give the URL of its Streamable HTTP endpoint instead of a command, and any headers it needs:

```
uv run nottwice mcp-proxy --contracts contracts.toml --url https://example.com/mcp --header "Authorization: Bearer ${SERVICE_TOKEN}"
```

`${NAME}` in a header is read from the environment by the proxy, so a token stays out of the command line and out of your MCP client's settings file: set it in the client's `env` for the proxy instead. Write a literal `$` as `$$`. By default the proxy talks to your client over stdio, so a client that starts local MCP servers can start it as one.

A client that connects to MCP servers by URL can reach the proxy over Streamable HTTP instead:

```
uv run nottwice mcp-proxy --contracts contracts.toml --listen 127.0.0.1:8800 -- <command that starts the MCP server>
```

The client then connects to `http://127.0.0.1:8800/mcp`. Each client connection is its own agent session, and all of them share one journal, so a client's retry is recognised while another client's own request is carried out. Anyone who can reach the port can call the server's tools with the proxy's access to them, so the proxy listens beyond this machine only with a token: `--listen 0.0.0.0:8800 --listen-token-env PROXY_TOKEN` makes every request carry `Authorization: Bearer <the value of PROXY_TOKEN>`. Use HTTPS in front of it (a reverse proxy) if the token crosses a network.

The proxy waits 30 seconds for the server's answer to a guarded call, then treats the outcome as unknown. Set `--call-timeout SECONDS` below your client's own timeout: the client then gets the guard's answer instead of giving up and sending the call again.

**With the OpenAI Agents SDK.** Its MCP client resends `call_tool` when a reply is lost if `max_retry_attempts` is set, so a refund can run twice ([openai/openai-agents-python#6366](https://github.com/openai/openai-agents-python/issues/6366); the SDK documented this but kept the behaviour). Start the proxy as the SDK's MCP server instead of the server itself: `MCPServerStdio(params={"command": "nottwice", "args": ["mcp-proxy", "--contracts", "contracts.toml", "--call-timeout", "8", "--", ...]}, client_session_timeout_seconds=10)`. `uv run --with openai-agents python examples/openai_agents_mcp_retry.py` shows the difference without an API key: two refunds straight to the server, one through the proxy.

If the server goes away, because it restarts or the program the proxy started ends, the proxy connects to it again, and keeps trying, waiting up to 30 seconds between tries. A guarded call that fails meanwhile is an unclear outcome, settled as its contract allows: a Keyed call is resent with its key once the server is back.

A proxy started for one task can name it with `--task`. A call that the server's input schema rules out, such as one with a required argument left out, is not sent either.

To start a contracts file for a server you have not described yet:

```
uv run nottwice suggest-contracts --out contracts.toml -- <command that starts the MCP server>
uv run nottwice suggest-contracts --out contracts.toml --url https://example.com/mcp
```

It reads the server's tool list and calls no tool. Every tool that may change something starts as `blind`, which is never resent. What the server's MCP hints (`idempotentHint` and so on) or argument names suggest is written as a comment for you to check: the MCP specification says hints cannot be trusted, so they never decide.

## Limits

- The guard is only as safe as the tool's contract. After an unclear outcome, a tool with no key and no lookup needs a person.
- A retry that writes an identifying value differently (`c17` for `C17`) is taken for a new action, unless the contract says capitals do not matter.
- Checking cannot guarantee exactly-once behaviour without a known bound on delays. When real delays exceed the declared settle time, duplicates still happen, and the lab measures how often.
- With `on_not_found="resend"`, a request that arrives very late, to a tool with no request key, can be duplicated (see the held-out check). The default asks a person instead.
- A lookup that lags behind writes can also lead to a duplicate, unless it reports how recent it is (`as_of_field`).
- A lookup must return every matching item made since the request. The guard does not follow pages.
- A model can report "done" when a receipt said `needs_human`. `report()` corrects the status, but not the model's summary text, and it cannot catch a wrong action the model chose to make. `report()` covers everything recorded under the same task name; without a name, that includes what earlier runs left unresolved. Behind the MCP proxy the check is not applied, because the client's final answer never passes through it.
- The proxy passes on a server's tools only, not its resources or prompts.
- When the proxy connects to a server again, it does not start a new session with each client. A server that keeps state per session starts afresh, and the client is not told.
- LangChain's response cache hands out a reply again with the same message ID. If one thread gets the same cached reply twice, the two count as one call.
- Behind the MCP proxy there is no call ID. A framework that runs a step again sends a new request, and after a successful first call it counts as a new one.
- The proxy learns that a client stopped waiting from MCP's cancellation notice. A client that gives up without sending one, then calls again, gets a second action.
- The shop is simulated, and the results come from one local 7B model.

## Prior work

This project builds on Li (2026), [*Where Does Exactly-Once Live?*](https://arxiv.org/abs/2609.29095); Trofimov and Novikov (2026), [*Agent Recovery Gone Wrong*](https://arxiv.org/abs/2611.31554); [IdempotencyBench](https://github.com/gssanjana4/idempotencybench); and [faultline](https://github.com/pritichaudhariii/faultline). Liu, Liu and Lu (2026), [*RetryBench*](https://arxiv.org/abs/2610.15884), score whether a model's retry is justified by a key or by proof that the call never ran; S7 applies that test inside the guard instead. The guard, the fault sandbox and the finding that request IDs help are not new. What this project adds is a measurement of telling retries from intended repeats, of what safety costs in escalations and missed actions, and measured on a small local model. The full list is in [docs/ARCHITECTURE.md](ARCHITECTURE.md#references).
