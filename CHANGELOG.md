# Changelog

Each release lists what changed for someone using NotTwice. The design decisions behind each change are in [docs/adr/](docs/adr/).

## 0.2.0 (2026-12-31)

**Read this first: tools may now be called in parallel.** Calls for different actions no longer wait for each other, in `GuardedTools` and in the MCP proxy. If a tool of yours is not safe to call from two threads at once, protect it with a lock of its own. Two identical calls are still never sent at the same time.

- **The MCP proxy reaches remote servers over Streamable HTTP.** `nottwice mcp-proxy --url https://.../mcp` puts the guard in front of a hosted MCP server, with `--header` for authentication; `${NAME}` in a header is read from the environment. `suggest-contracts` takes `--url` too.
- **The MCP proxy can serve its clients over Streamable HTTP** with `--listen HOST:PORT`. Each client connection is its own agent session, sharing one journal. It listens only on this machine unless given a token (`--listen-token-env NAME`) that every request must carry.
- **A slow call no longer holds up the others.** Calls for one action still take turns, but calls for other actions run at the same time, in `GuardedTools` (from threads, or `acall` from tasks) and in the MCP proxy, for all its clients. Your tools may therefore be called in parallel, for different actions. `GuardedTools(parallel=...)` sets how many `acall`s run at once (32).
- **Arguments can be kept out of the journal.** A contract's `redact` names arguments, such as a card number, that are sent but never written down. After a crash, an action that would have to be sent again without them goes to a person.
- **`nottwice prune --older-than DAYS`** deletes actions that are done or failed and have not changed for that long. A later action never reuses a deleted one's key.
- **Reply fields can be kept out of the journal** with `redact_result`. The caller that got the reply still sees them in its receipt.
- **The guard's events can go to Python logging** with `on_event=log_events()` from `nottwice.adapters.logs`, with each field as a `nottwice.*` attribute; the MCP proxy takes `--log LEVEL`.
- **A new journal file is readable only by its owner** on Linux and macOS.
- **A person can be told at once** when an action needs them: `GuardedTools(on_needs_human=...)`, or `webhook(url)` from `nottwice.adapters.alerts` to post a Slack-style message; the MCP proxy takes `--alert-url`.
- **The MCP proxy connects again** when its server restarts or ends, instead of failing every later call. A call that fails is checked with a ping first, so one bad call does not cut off the others.
- **A retry after a crash settles the action** that the crashed worker left half sent, as `recover()` would, instead of answering `needs_human` until `recover()` runs.
- **`nottwice mcp-proxy --call-timeout SECONDS`** sets how long to wait for the server's answer to a guarded call (30). Keep it below the client's own timeout.
- **An example with the OpenAI Agents SDK** (`examples/openai_agents_mcp_retry.py`) reproduces openai/openai-agents-python#6366, a refund made twice by the SDK's MCP retry, and shows the proxy making it once.
- **Fixed: the proxy now serves clients of MCP's newer protocol (2026-07-28)**, such as the OpenAI Agents SDK. It passed such a client's request details on to the server, which refused them.
- **Fixed: a server the proxy starts gets the proxy's environment.** It got only a few variables before, so a token set for the proxy in a client's settings did not reach the server.
- **`GuardedTools` can be closed**, with `close()` or a `with` block, letting go of the journal, its lock file and its threads.
- **The journal records its format.** An older journal is upgraded on opening; one written by a newer NotTwice is refused instead of misread.
- **Tested on Python 3.11 to 3.14, and on Windows and macOS as well as Linux.**
- **The demo shop serves over HTTP** with `nottwice mcp-shop --http HOST:PORT`.

## 0.1.0 (2026-12-30)

The first release.

- **The guard** (`nottwice.core`, standard library only). It commits every action to a SQLite journal before sending it, and settles an unclear outcome as the tool's contract allows: `Keyed`, `Lookup`, `Blind` or `Natural`.
- **Retry or repeat.** A call is a retry only if this agent session has not yet been told the earlier one was done, so a wanted second action still happens.
- **Proof before a resend.** A `Lookup` tool that finds nothing asks a person, unless the service stores a reference and refuses late requests (`ref_param`, `expiry_param`). A lookup that says how recent it is (`as_of_field`) is not trusted when it lags.
- **The agent's final claim is checked** against the journal with `report()`.
- **A person can settle open actions** with `nottwice unresolved` and `nottwice resolve`, or `unresolved()` and `resolve()` in code.
- **Adapters:** plain Python functions, sync or async (`GuardedTools`); a LangGraph tool node that survives re-runs with call IDs (`nottwice[langgraph]`); and a proxy in front of any MCP server, with a contracts file drafted from the server's tool list (`nottwice[mcp]`).
- **Crash safety.** Recovery from the journal; every commit is flushed to disk; several processes can share one journal, and none takes over an action that another is still carrying out.
- **The lab:** a simulated shop, 9 fault types, 32 tasks, 11 strategies, a grader, statistics, reports and an HTML run inspector, with results on `qwen2.5:7b`.
