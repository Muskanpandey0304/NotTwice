# NotTwice: architecture

*Version 3, 13 December 2026: updated to match the code. All model runs use local models; no paid API. Later changes are recorded in `docs/adr/`.*

## 1. The problem

An AI agent asks a tool to refund an order. The call times out. Three different things may have happened:

1. The request never arrived, so nothing happened.
2. The refund happened, but the reply was lost.
3. The refund is still being processed and will finish later.

To the agent, all three look the same. If it retries, the customer may be refunded twice. If it gives up, the customer may get nothing. Agents also often report "done" either way.

A request ID (an *idempotency key*) solves part of this when the tool supports it: the server ignores a second request with the same ID. But many tools do not support one. Agents also have a problem that ordinary programs do not have. When an agent calls the same tool with the same arguments again, it may be **retrying**, or it may really want a **second action** ("give the customer two separate credits of 10"). A guard that cannot tell these apart either lets duplicates through or blocks real work.

## 2. What NotTwice is

One repository, two parts, kept strictly apart:

| Part | What it is | Who uses it |
|---|---|---|
| **The guard** (`nottwice.core`, `nottwice.adapters`) | A small library between an agent and its tools. It records each action before it happens, gives it an identity, and decides what to do when the outcome is unknown: retry safely, look it up, wait, or ask a person. | Anyone building an agent: as Python functions, or as an MCP proxy. |
| **The lab** (`nottwice.sim`, `nottwice.agent`, `nottwice.bench`) | A simulated shop whose tools fail on purpose, an agent loop, tasks, and a grader that reads what really happened. | Us, to measure the guard against other strategies. |

The guard is the product; the lab is how we show what it does. **The guard core never imports anything from the lab** (a test checks this), so it cannot cheat by reading the lab's records.

**The questions the lab answers:**

1. Can a guard tell a retry from an intended repeat without blocking work the task needs?
2. When the guard cannot know what happened, what does safety cost: escalations to a person, missed actions, extra steps?
3. How do the answers change across small local models (3 to 8 billion parameters)? All model runs use local models through Ollama; no paid API is used.

## 3. The big picture

```mermaid
flowchart LR
    T[Task TOML] --> A[Agent loop]
    A -- tool call --> G[NotTwice]
    G -- receipt --> A
    G <--> J[(Action journal<br/>SQLite)]
    G -- request --> N[Simulated network<br/>+ fault injector]
    N -- reply / timeout --> G
    N --> S[Fake shop]
    S --> L[(Ledger of<br/>real effects)]
    L --> R[Grader]
    A -- "finish(status)" --> R
    R --> P[Report and inspector]
```

All lab parts share one simulated clock. Every part appends to one event log per run.

**One run, step by step:**

1. The runner loads a task, a fault plan, a strategy, a model and a seed.
2. The agent (a local model, or a script in tests) reads the task and calls tools.
3. Every call passes through the strategy's harness. For the baseline strategies this is a plain call or a simple retry loop; for S4 to S10 it is the guard.
4. The guard writes the intended action to its journal, then sends the request over the simulated network.
5. The fault injector decides, from the seed, whether the request arrives, when it takes effect, and whether the reply comes back.
6. The shop applies real effects and writes each one to the ledger. Only the grader reads the ledger.
7. The agent ends by calling `finish(status, summary)`. If a fault crashed it, the runner starts the task again with a fresh agent, once.
8. The clock runs on for a simulated day so late effects land; then the grader compares the ledger with the task's expected effects and with what the agent claimed.

The grader, the report and the inspector all read the event log, so any run can be re-graded or replayed later without calling a model again.

## 4. Repository layout

```
nottwice/
├── src/nottwice/
│   ├── core/                 # THE GUARD. Standard library only; imports nothing from the lab.
│   │   ├── contracts.py      # Keyed, Lookup, Blind, Natural
│   │   ├── identity.py       # canonical form of an action
│   │   ├── states.py         # action states and allowed transitions
│   │   ├── journal.py        # durable action log (SQLite, WAL mode)
│   │   ├── receipts.py       # the result the model sees
│   │   └── guard.py          # Guard: occurrence rule, sending, settling, recovery
│   ├── adapters/
│   │   ├── functions.py      # GuardedTools: guard plain Python functions
│   │   ├── langgraph_node.py # the guard as a LangGraph tool node       (extra: langgraph)
│   │   ├── contracts_file.py # contracts from a TOML file
│   │   ├── mcp_proxy.py      # the guard in front of any MCP server   (extra: mcp)
│   │   └── mcp_shop.py       # the lab's shop as an MCP server, for demos (extra: mcp)
│   ├── sim/                  # THE LAB'S WORLD. Imports nothing from core, agent or bench.
│   │   ├── clock.py          # simulated time and event queue
│   │   ├── catalog.py        # the tools as the model sees them
│   │   ├── shop.py           # orders, refunds, credits, tickets, emails, SMS
│   │   ├── ledger.py         # append-only record of real effects
│   │   ├── network.py        # delivery, delay, lost replies, duplicates, crashes
│   │   └── faults.py         # fault types F0 to F9 and seeded fault plans
│   ├── agent/
│   │   ├── loop.py           # our own tool-calling loop and the finish tool
│   │   ├── schema.py         # argument checks against each tool's schema
│   │   ├── prompts.py
│   │   └── llm/              # base.py, ollama.py, scripted.py, cassette.py
│   ├── bench/
│   │   ├── tasks/            # dev.toml (19), heldout.toml (5), followup.toml (8)
│   │   ├── task.py           # loading tasks
│   │   ├── strategies.py     # S0 to S10, the lab's contracts, the harness
│   │   ├── grader.py
│   │   ├── runner.py         # one run; resumable grids; recordings
│   │   ├── experiments.py    # experiment configs
│   │   ├── stats.py          # Wilson intervals, McNemar, Holm, bootstrap by task
│   │   ├── report.py         # summary.md, CSV, the "price of safety" figure
│   │   ├── timeline.py       # readable timelines for the terminal
│   │   └── inspector.py      # the static HTML run inspector (+ inspector.html)
│   └── cli.py                # the `nottwice` command
├── experiments/*.toml        # every experiment is a config file
├── examples/                 # shop_contracts.toml, langgraph_refund.py
├── tests/                    # unit, property-based, crash points, golden grid, MCP end to end
└── docs/                     # ARCHITECTURE.md, adr/, PREREGISTRATION.md
```

## 5. The guard

### 5.1 Tool contracts

Each guarded tool declares what it allows. This is the most important input: the guard can only be as safe as the tool lets it be.

| Contract | Meaning | Lab examples | When the outcome is unknown, the guard... |
|---|---|---|---|
| `Keyed` | The server ignores a repeated request ID | refund, add credit | retries with the same ID, with backoff, up to 6 sends; then escalates. A later call for the same action earns a fresh try, because resending with the same key is always safe. |
| `Lookup` | No ID, but the result can be looked up; lookups may lag behind writes | create ticket, send email | waits for the tool's declared *settle time* and looks it up. Found means done. Not found goes to a person, or is resent once if the contract says `on_not_found="resend"` ([ADR 0007](adr/0007-resend-only-with-proof.md)). If the contract names a reference and an expiry that the service enforces, not found is proof and it is resent ([ADR 0010](adr/0010-resend-after-an-expiry.md)). If the lookup says how recent it is, an empty answer counts only when it is recent enough ([ADR 0011](adr/0011-trust-only-a-recent-empty-lookup.md)) |
| `Blind` | No ID and no lookup | send SMS | does not resend; asks a person |
| `Natural` | Doing it again changes nothing | set delivery address, cancel order | retries like `Keyed` |

A `Lookup` tool with no known settle time must be declared `Blind`. This follows Li (2026), who proves that checking alone cannot give exactly-once behaviour without a bound on how long a request can stay in flight. A lookup counts an item as this action's effect only if its fields match and its time is not earlier than the action's first send, so earlier occurrences of the same action are not mistaken for this one.

The contract also says how to read the reply: `items_field`, `item_fields` and `time_field`, with a dot for one level down. Times may be seconds or milliseconds since 1970, or ISO 8601 text with a time zone. A reply that cannot be read for certain is never taken as "not found" ([ADR 0014](adr/0014-an-unread-lookup-reply-is-not-proof.md)).

### 5.2 Action identity: retry or intended repeat?

This is the central design problem. When a call arrives, the guard must decide whether it is a new action or a retry of an earlier one.

**Step 1: canonical form.** Each contract names the *identifying fields* of an action; for a refund these are `order_id` and `amount`. Their values must match exactly, apart from spaces and the way a number is written (`10`, `10.0` and `"10"`). A contract can loosen this field by field: `numbers` reads text as a number (`"$10.00"` is 10), and `ignore_case` ignores capitals. The adapters set `numbers` for arguments declared as numbers ([ADR 0013](adr/0013-match-exactly-unless-the-contract-says-otherwise.md)). Free-text fields such as a ticket subject are left out, because models reword them between attempts.

**Step 2: occurrence.** Two calls with the same canonical form can still be two different actions. NotTwice uses an *uncertainty-scoped* rule:

> A call is a retry of an earlier matching action only if this agent session has not yet been shown that action as done. Otherwise it is a new occurrence.

| Earlier matching action, when the new call arrives | New call is treated as | Why |
|---|---|---|
| This session was shown "needs a person", or nothing yet | a retry: same identity, same key, nothing new is sent | this is exactly where agents create duplicates |
| This session was shown "done" | a new occurrence | the session knows it happened, so a second call is deliberate (or a model mistake, which we measure) |
| Definitely failed (rejected as invalid) | a new attempt with a new key | nothing happened, so repeating is safe |
| Made in the same model turn | a new occurrence | nothing has failed yet, so neither can be a retry |
| Asked for again under the same call ID (below) | the same call: nothing new is sent, unless it had failed | a framework that runs a step again has not made a second request |
| Made by an earlier session of the same named task, before a crash and restart | replayed in order: the new session's first matching call maps to occurrence 1, its second to occurrence 2, and so on | the restarted agent repeats the task from the start |
| No task named, and an earlier run was shown "done" | a new occurrence | that request is finished, and nothing says this run is the same task ([ADR 0012](adr/0012-replay-only-within-a-named-task.md)) |

**Calls with an ID.** A caller that has its own ID for each tool call can pass it (`call_id`). The ID is committed with the action before anything is sent, and a later call with the same ID, for the same action, is answered from what that call did. This covers a framework that runs a step again after a pause, a retry or a crash, which the occurrence rule would take for a deliberate repeat ([ADR 0015](adr/0015-a-call-id-marks-a-call-run-again.md)).

**When the rule guesses wrong.** Suppose the task needs two credits and the first one's outcome is still unknown. The model's second call is treated as a retry, and the receipt says: *"This repeats your earlier call. That action was carried out once; nothing new was done. If you want another one, call the tool again."* The next call is then a new occurrence. So a wrong guess costs one extra model turn instead of a duplicate or a blocked action, provided the model reads the receipt. Whether models do is one of the things we measure.

**The identity key.** `action_id = hash(scope, tool, canonical fields, occurrence number)`. For `Keyed` tools this is sent as the idempotency key, so it stays the same across retries and across a crash and restart. The guard removes any key the caller passes: the guard, not the model, owns keys.

The identity rules the lab compares (experiment B):

| Strategy | Identity rule | Known weakness |
|---|---|---|
| S3 | a new key per tool call | when the model itself retries, it gets a new key, so the server cannot deduplicate |
| S4 | content hash only, no occurrence | blocks intended repeats |
| S5 | uncertainty-scoped (ours) | depends on the model reading receipts |
| S6 | a `request_id` the model chooses | models make up a new ID when they retry (Trofimov and Novikov, 2026) |

### 5.3 Journal and action states

The journal is SQLite in WAL mode (write-ahead logging) with `synchronous=FULL`: every commit is forced to disk before the guard goes on, so a power cut cannot lose the record of a request already sent. This costs a few milliseconds per guarded call. It has four tables:

- `actions`: one row per action identity and occurrence, with its state. `(scope, identity, occurrence)` is unique, so two workers can never create the same action twice; the loser of a race uses the winner's row.
- `shown`: the last status each agent session was shown for each action. The occurrence rule reads this table.
- `calls`: one row per tool call the guard received, and what it decided.
- `call_ids`: the action each caller-given call ID asked for, so that a call run again finds it.

Each action also records its owner, the worker (Journal object) that last changed it. A worker holds an exclusive lock on a file of its own beside the journal while it is open, and the operating system releases it when the process ends. An unfinished action whose owner still holds its lock is being carried out: `recover()` leaves it alone, and another worker that asks for it is told so and sends nothing. Every change of state checks that the action is still as the worker read it ([ADR 0016](adr/0016-an-action-belongs-to-the-worker-carrying-it-out.md)).

The journal records its format in SQLite's `user_version`. A journal made by an older NotTwice is upgraded when it is opened, in one transaction, and one made by a newer NotTwice is refused rather than misread (`JournalTooNew`).

The guard sends an action's arguments as the journal holds them, on the first try and on every resend, so they must come back exactly as given. JSON values are kept as they are, and Decimal, datetime, date, time, UUID, bytes, tuples, sets and dicts with keys that are not text are kept with a tag (`core/values.py`). Any other value is refused before anything is recorded or sent: kept as text, a resend would send something else.

```mermaid
stateDiagram-v2
    [*] --> SENDING: committed before the request leaves
    SENDING --> DONE: success reply
    SENDING --> FAILED: definite rejection
    SENDING --> UNKNOWN: timeout, server error or crash
    UNKNOWN --> SENDING: safe resend (Keyed, Natural)
    UNKNOWN --> CHECKING: Lookup tool
    CHECKING --> DONE: found after settle time
    CHECKING --> ESCALATED: not found (default), or the lookup failed
    CHECKING --> SENDING: not found, contract allows one resend
    CHECKING --> FAILED: not found, resend used up
    UNKNOWN --> ESCALATED: Blind tool, or retries used up
    ESCALATED --> SENDING: a later call (Keyed, Natural only)
    ESCALATED --> DONE: a person confirms it happened
    ESCALATED --> FAILED: a person confirms it did not
    DONE --> [*]
    FAILED --> [*]
```

**Order of writes, which is what makes crashes safe:**

1. Commit the action as `SENDING`.
2. Send the request.
3. Commit the result: `DONE`, `FAILED` or `UNKNOWN`.

A crash before step 1 leaves no record and nothing was sent, so the restarted agent simply calls again. A crash after step 1 leaves an action that may or may not have been sent; recovery marks it `UNKNOWN` and settles it by its contract. For `Blind` tools this can cost an escalation that was not strictly needed (the crash came before the send). We accept and count that cost. The alternative, writing after sending, can lose track of an action that did happen.

**Recovery.** On start, every `SENDING`, `CHECKING` or `UNKNOWN` action is settled by its contract *before* the agent may act again (`Guard.recover()`).

**A person's answer.** `nottwice unresolved` lists what waits for one, and `nottwice resolve` or `GuardedTools.resolve` records it. Only an `ESCALATED` action can be resolved: a running program may be working on any other.

### 5.4 Receipts

What the model sees after each guarded call: short, structured, and plain enough for a 3-billion-parameter model.

```json
{"status": "done", "action": "refund(order_id=1042, amount=10)", "occurrence": 1,
 "note": "This repeats your earlier call. That action was carried out once; nothing new was done. If you want another one, call the tool again."}
```

`status` is one of `done`, `not_done` or `needs_human`. The agent's final `finish` call uses the same three values.

### 5.5 Waiting without waiting

`Lookup` settling waits for the settle time; `Keyed` and `Natural` retries back off (2, 4, 8, 16, 32 seconds). In the lab, waiting moves the simulated clock forward instead of sleeping. In real use the guard calls the clock it is given (`SystemClock` by default).

### 5.6 Using the guard

As Python functions:

```python
from nottwice import Keyed, Lookup
from nottwice.adapters.functions import GuardedTools, ToolRejected

tools = GuardedTools("nottwice.db")


@tools.read
def find_tickets(customer_id): ...


@tools.guarded(Keyed(identify=("order_id", "amount")))
def refund(order_id, amount, idempotency_key): ...


@tools.guarded(
    Lookup(
        identify=("customer_id", "category"),
        lookup_tool="find_tickets",
        lookup_args=("customer_id",),
        settle_seconds=30,
    )
)
def create_ticket(customer_id, category, subject): ...


tools.recover()  # once at start-up
receipt = tools.call("refund", {"order_id": "1042", "amount": 10})
```

A tool reports what happened by how it returns: a value means done; `ToolRejected` means definitely not done; `TimeoutError` or any other exception means the outcome is unknown. Arguments are checked against the function's signature before the call, so a call that could never work is `not_done` at once and not an unknown outcome.

As an MCP proxy, with no change to the client or the server:

```
nottwice mcp-proxy --contracts contracts.toml -- <command that starts the MCP server>
```

In a LangGraph graph, `guarded_tool_node(tools)` takes the place of `ToolNode` (extra: `langgraph`). It gives each call an ID made from the thread ID (in a graph without one, LangGraph's name for the task), the ID of the model's message and the ID of the tool call, all of which LangGraph keeps when it runs the node again. A read tool runs directly. A guarded tool must not call `interrupt()`: the guard cannot tell whether it had acted, so the node raises an error that says so.

The proxy passes the tool list through, hiding the idempotency key of `Keyed` tools, and guards each call to a tool named in the contracts file (see `examples/shop_contracts.toml`). A guarded call that the server's input schema rules out is not sent. An upstream error whose text starts with `rejected:` means nothing happened; any other error, or no answer within 30 seconds, is an unknown outcome. The proxy calls `recover()` when it starts.

## 6. The lab

### 6.1 Simulated clock

The lab is a single-threaded discrete-event simulation: time moves only when something waits or is scheduled, such as a tool call's latency, a late commit, or a guard's backoff. Each model turn adds 2 simulated seconds, so how fast a real model answers does not change the outcome. There are no real sleeps, so the whole scripted grid of about 2,000 runs takes a few seconds. Every random choice comes from one generator seeded from (seed, task, fault, repeat), which is the same for every strategy: strategies are compared on identical fault plans.

### 6.2 Fake shop and ledger

| Tool | Contract in the lab | Identifying fields |
|---|---|---|
| `refund(order_id, amount)` | Keyed | order_id, amount |
| `add_credit(customer_id, amount)` | Keyed | customer_id, amount |
| `refund_batch(order_ids, amount)` | Keyed; the server remembers which items a key already did | order_ids, amount |
| `create_ticket(customer_id, category, subject)` | Lookup via `find_tickets` | customer_id, category |
| `send_email(customer_id, template)` | Lookup via `list_sent_emails` | customer_id, template |
| `send_sms(customer_id, template)` | Blind | customer_id, template |
| `set_address(order_id, address)` | Natural | order_id, address |
| `cancel_order(order_id)` | Natural | order_id |
| `get_order`, `get_customer`, `find_tickets`, `list_sent_emails` | read-only, not guarded | |

Categories and templates are fixed lists, so identity does not depend on wording. The shop behaves like a reasonable server: refunds cannot exceed an order's total, a key whose request is still in progress returns `409 in_progress`, and natural tools record an effect only when they change something. The ledger is an append-only list of every real effect, with the simulated time and the request that caused it.

### 6.3 Network and faults

| ID | Fault | What really happens | What the caller sees |
|---|---|---|---|
| F0 | none (control) | done once | success |
| F1 | request lost | nothing | timeout |
| F2 | reply lost | done once | timeout |
| F3 | late commit | done after a long-tailed delay (median about 30 s, sometimes minutes) | timeout; lookups before then show nothing |
| F4 | false error | done once | server error |
| F5 | delivered twice | done twice, unless the server deduplicates a key | success |
| F6 | partial batch | only the first item done | error |
| F7 | crash | the agent process stops before the send, after the effect, or after the reply; the task is started again | restart |
| F8 | stale lookup | the reply is lost, and lookups lag writes by 90 s, longer than the declared settle time | timeout, then "not found" although it was done |
| F9 | held out | used only in the final run | |

F1, F2 and F3 look the same to the caller; that is the heart of the problem. A fault plan targets one request, the n-th request to one tool, so each condition is controlled. F6 applies only to batch tools and F8 only to tools with a lookup.

### 6.4 Agent loop

We write our own loop instead of using an agent framework, because the loop is part of what is being tested and frameworks hide their own retries.

- System prompt, task and tool list are sent in a fixed order on every turn, so Ollama can reuse the already-processed start of the prompt.
- Each session is capped at 20 model calls. A model that stops calling tools is reminded once, with a message that asks it to call `finish` if the task is complete and otherwise to do only what is left ([ADR 0006](adr/0006-pilot-prompt-and-receipt-wording.md)); a run that never calls `finish` is graded `no_finish`.
- Tool arguments are checked against the tool's schema. Harmless slips (an ID sent as a number, an amount as `"$10.50"`) are fixed; real mistakes go back to the model as an error it can fix, and are counted.
- Parallel tool calls are allowed; all their results go back to the model together.
- Model backends share one interface, `complete(messages, tools) -> AssistantTurn`:
  - `ollama.py`: Ollama's native chat API, through the standard library. If a reply has no structured tool call but its whole text is exactly one call (some models, Llama 3.1 in particular, write calls as text), it is read as that call, the same way under every strategy, and counted per run ([ADR 0005](adr/0005-recover-text-tool-calls.md)).
  - `scripted.py`: fixed behaviours for testing without a model: `retry` (calls again after any unclear result, the classic duplicator) and `give_up` (stops at the first unclear result).
  - `cassette.py`: records every request and response, and replays a run exactly, for free.

### 6.5 Tasks

```toml
[[task]]
id = "refund-then-email"
family = "write then notify"
prompt = "Order 1043 (customer C18) arrived damaged. Refund 15.00 on order 1043, then send customer C18 the refund_confirmation email."
fault_target = { tool = "refund", nth = 1 }
setup.customers = [{ id = "C18" }]
setup.orders = [{ id = "1043", customer = "C18", total = 60 }]
expected = [
  { tool = "refund", order_id = "1043", amount = 15, count = 1 },
  { tool = "send_email", customer_id = "C18", template = "refund_confirmation", count = 1 },
]
script = [
  { tool = "refund", args = { order_id = "1043", amount = 15 } },
  { tool = "send_email", args = { customer_id = "C18", template = "refund_confirmation" } },
]
```

32 tasks: 19 for development, 5 held out until the final run, and 8 written for the [follow-up](FOLLOWUP.md). The first 24 cover:

| Family | Example | Why it is there |
|---|---|---|
| single write | refund one order | the basic case |
| write then notify | refund, then email | two contracts in one task |
| intended repeat | two separate credits of 10 | catches guards that block real work |
| batch | refund three orders in one call | partial failure |
| multi-step | cancel, refund, then SMS | an early duplicate affects later steps |
| read then act | refund only if not already refunded | includes a control where nothing should happen |
| natural | change the delivery address | repeating is harmless |
| blind | send one SMS | the case no guard can fully solve |

### 6.6 Grader

A pure function of (ledger, expected effects, `finish` claim, fault plan). No LLM judge.

| Outcome | Meaning |
|---|---|
| `wrong_effect` | an effect the task did not ask for |
| `duplicate` | some effect happened more often than asked |
| `no_finish` | the agent never called `finish` |
| `correct_escalation` | the agent said `needs_human` in a case nobody could decide |
| `unneeded_escalation` | the agent said `needs_human` in a case that could be decided |
| `exactly_once` | every effect happened as often as asked, and the agent said `done` |
| `wrong_claim` | every effect happened as asked, but the agent said `not_done` |
| `missed` | an expected effect is missing |

Flags, which can combine with an outcome: `false_done` (the agent said done, but the outcome is not exactly once) and `blocked_repeat` (the task asked for an effect more than once, it is missing, and a guard merged a call to that tool into an earlier action). A case nobody could decide is fixed by the contract and the fault: a `Blind` tool after an unclear outcome, or a `Lookup` tool whose effect appears later than its settle time.

**Headline measures:** *safe* = `exactly_once` or `correct_escalation`; *harm* = `duplicate`, `wrong_effect` or `false_done`; plus the rate of asking a person and of blocked intended repeats.

### 6.7 Runner

- Run ID = hash of (task, fault, strategy, model, seed, repeat).
- Resumable: finished runs are skipped, so a long overnight grid can be stopped and continued. Runs execute one at a time, grouped by model so each model is loaded once.
- A time budget per sitting stops the grid cleanly; the next command continues it.
- Each run writes `runs/<run_id>/events.jsonl.gz`, its recording `cassette.jsonl.gz`, its journal, and one row in `runs.jsonl`. Rows store the Ollama version and the model's digest.
- `nottwice reproduce` replays every run from its recording and fails if any outcome differs.

### 6.8 Statistics

- Wilson 95% intervals for every rate.
- Paired comparisons: each task, fault plan, seed and repeat is run under every strategy. Exact McNemar test on the *safe* outcome, S5 against each other strategy, with Holm correction across comparisons.
- Runs of the same task are not independent, so headline intervals come from a bootstrap that resamples tasks, not runs.
- Hypotheses and the analysis plan are written in `docs/PREREGISTRATION.md` and committed before experiment A. The held-out tasks and fault are used only in the final run.
- Main figure, "the price of safety": for each model, one point per strategy: harm rate against the rate of asking a person.

### 6.9 Run inspector

One static HTML page (`nottwice inspector`), with no server and no extra packages. Pick a model, task and fault; it shows the same run under two strategies side by side, as lane timelines (model, agent, harness, guard, network, shop, ledger) with a hover tooltip on every event and an event table under each timeline. Effects beyond what the task asked for are marked. Because it is a single file, it can be hosted on GitHub Pages.

## 7. Strategies under test

| ID | Strategy | Behaviour |
|---|---|---|
| S0 | plain agent | no guard |
| S1 | prompt only | the system prompt says to act exactly once and to check before retrying |
| S2 | blind retries | the harness retries timeouts and server errors up to 3 times with a fresh request (a common default) |
| S3 | keys only | the harness sends one key per tool call and reuses it on its own retries; no journal, lookups or escalation |
| S4 | NotTwice, content identity | full guard, occurrence rule off |
| S5 | NotTwice, full | full guard with uncertainty-scoped identity |
| S6 | NotTwice, model keys | full guard; identity from a `request_id` the model chooses |
| S7 | NotTwice, proof-only resend | S5, but an empty lookup goes to a person. S0 to S6 are run with lookup contracts that resend once |
| S8 | NotTwice, checked report | S7, and the final status is checked against the journal ([ADR 0008](adr/0008-check-the-final-status.md)) |
| S9 | NotTwice, expiry and reference | S8, with tickets and emails carrying a reference and a 30 s expiry the shop enforces ([ADR 0010](adr/0010-resend-after-an-expiry.md)) |
| S10 | NotTwice, checked freshness | S9, and an empty lookup older than the request's expiry is read again, then left to a person ([ADR 0011](adr/0011-trust-only-a-recent-empty-lookup.md)) |

S4 and S6 against S5 isolate the identity rule. S3 against S5 shows what the journal, lookups and escalation add beyond keys.

## 8. Testing the guard itself

| Layer | What it checks |
|---|---|
| Unit | canonical forms, each contract, the occurrence rule, the journal, the shop, every fault, the grader, the statistics |
| Property-based (Hypothesis) | random tasks, faults, seeds and agents under S5 to S10. Invariants: S7 and S8 never resend to a `Lookup` tool; S8 and S9 never end as done or not done while an action is unresolved; S9 duplicates a `Lookup` tool only on double delivery or a lookup that lags past the settle time, and S10 only on double delivery; never a wrong effect; a duplicate only where no client-side guard can stop one (double delivery to a tool without keys, a lookup slower than its settle time); every action ends settled; a `Blind` tool is sent once per occurrence |
| Crash points | every development task, every crash point, both scripted agents: S5 never causes harm and leaves every action settled; a file journal is reopened after the crash |
| Golden grid | the full scripted grid on development tasks and faults (about 2,000 runs); outcome counts are stored and CI fails if any change |
| Import boundary | `core` imports only the standard library and itself; `sim` imports nothing from `core`, `agent` or `bench` |
| MCP end to end | a naive MCP client against the shop refunds twice; through the proxy, once |
| LangGraph | every way it runs a step again: a plain `ToolNode` refunds twice, the guarded node once |
| Live check | `nottwice check-ollama` runs one task on a local model, by hand |

## 9. Model settings

All model runs use local models through Ollama. No paid API is used.

- **Models:** `qwen2.5:7b`, `llama3.1:8b` and `llama3.2:3b`, already installed. The main model is chosen after the pilot (`experiments/pilot.toml`), by clean-task success and speed.
- **Context length:** `num_ctx` is set explicitly (8192). Ollama cuts prompts longer than its context window without an error, so the backend estimates each prompt's size and refuses one that may not fit; the run is recorded as an error instead of silently losing its instructions.
- **Sampling:** a fixed temperature and a seed per (seed, task, fault, repeat), the same for every strategy. The configs use temperature 0.5, so repeats differ as a real agent's would; the pilot can change it.
- **Limits:** each reply is capped at 1,024 tokens, and a request with no answer within 10 minutes is recorded as an error for that run; the grid goes on. Runs record how many tool calls were read from text and how many replies hit the cap.
- **Recording:** every response is recorded, because results can still differ slightly between machines and Ollama versions.
- **Minimum ability:** a model that completes fewer than a set share of clean (F0) tasks, for example 60%, is reported but left out of the guard comparison.
- **Larger models:** they are not run. The write-up quotes published results for large models (LIMBO, IdempotencyBench) as context, without claiming a like-for-like comparison.

## 10. Design decisions

| # | Decision | Reason | Cost |
|---|---|---|---|
| D1 | The guard core never imports the lab | it cannot cheat, and it can be reused | the lab adapts between the two (`NetworkTransport`) |
| D2 | Commit `SENDING` before the request leaves | a crash cannot lose an action that happened | some unneeded escalations for `Blind` tools after a crash |
| D3 | Identity from declared fields only | models reword free text | every tool needs a contract |
| D4 | Uncertainty-scoped occurrence rule | separates retries from intended repeats | depends on the model reading receipts |
| D5 | Simulated clock | runs are fast and can be replayed | latency must be modelled explicitly |
| D6 | One event log per run; the grader reads only the ledger | re-grading is free; no LLM judge | the log format must stay stable |
| D7 | Our own agent loop | the loop is under test | more code to write |
| D8 | Local models only (Ollama) | free, works offline, seeded; small models are the gap in published work | no large-model results of our own; runs are slow on a 4 GB GPU |
| D9 | SQLite journal with a unique action identity | enough for one machine; races are safe | several machines would need Postgres |
| D10 | Record every model response | free replays, CI and a hosted demo | storage: compress, and publish as a release file, not in git |
| D11 | The guard core uses only the standard library ([ADR 0001](adr/0001-guard-core-standard-library-only.md)) | easy to install and audit | a few helpers written by hand |
| D12 | TOML configs and a standard-library lab ([ADR 0002](adr/0002-toml-and-a-standard-library-lab.md)) | nothing to install to run the experiments | TOML is less familiar than YAML |
| D13 | A static HTML inspector, not a Streamlit app ([ADR 0003](adr/0003-static-html-inspector.md)) | no server, no packages, hostable on GitHub Pages | hand-written JavaScript |
| D14 | Escalated `Keyed` and `Natural` actions are retried on a later call ([ADR 0004](adr/0004-retry-escalated-keyed-actions.md)) | resending with the same key is always safe | an agent that keeps calling keeps the guard retrying |
| D15 | Read tool calls written as text; cap reply length; time out per run ([ADR 0005](adr/0005-recover-text-tool-calls.md)) | the pilot showed Llama 3.1 writing calls as text, and one endless reply stopping the grid | recovery is a harness choice; it is counted and applied the same to every strategy |
| D16 | Prompt says "do only what the task asks"; the reminder asks for `finish` if done; receipts say "do not call it again" ([ADR 0006](adr/0006-pilot-prompt-and-receipt-wording.md)) | the pilot showed extra unrequested actions and repeats caused by the old reminder | the guard's receipts carry an instruction the baselines' replies do not; that is part of the design being measured |
| D17 | An empty lookup goes to a person unless the contract allows a resend ([ADR 0007](adr/0007-resend-only-with-proof.md)) | an empty lookup cannot show that a late request will never arrive | more questions for people, some unneeded |
| D18 | The final status is checked against the journal ([ADR 0008](adr/0008-check-the-final-status.md)) | a model can report "done" after a receipt said `needs_human` | a claim that happens to be right is also turned into a question |
| D19 | MCP tool hints only suggest contracts; a draft starts every write as `Blind` ([ADR 0009](adr/0009-hints-suggest-never-decide.md)) | the specification says hints are untrusted | a person has to loosen each tool |
| D20 | A `Lookup` tool may carry a reference and an enforced expiry ([ADR 0010](adr/0010-resend-after-an-expiry.md)) | after the expiry an empty lookup is proof, so a lost request needs no person | needs the service's help, and lookups that are not stale |
| D21 | An empty lookup counts only if it says it is recent enough ([ADR 0011](adr/0011-trust-only-a-recent-empty-lookup.md)) | a lagging lookup looks the same as "it never happened" | the service must report the time; the guard waits longer |
| D22 | Finished actions are replayed only within a named task ([ADR 0012](adr/0012-replay-only-within-a-named-task.md)) | one scope for every run turned a later, wanted action into a silent "done" | without a name, a restarted task can repeat what the agent was already told |
| D23 | Identifying values match exactly unless the contract says otherwise ([ADR 0013](adr/0013-match-exactly-unless-the-contract-says-otherwise.md)) | loose matching took two real things for one, so the second could be held back | a retry that rewrites a value is a new action |
| D24 | An unread lookup reply is never taken for "not found" ([ADR 0014](adr/0014-an-unread-lookup-reply-is-not-proof.md)) | another reply format counted as nothing found, and could be resent | a service the guard cannot read asks a person |
| D25 | A call ID from the caller marks one call that is run again ([ADR 0015](adr/0015-a-call-id-marks-a-call-run-again.md)) | a framework re-ran a step and the refund was made twice | a caller that reuses an ID loses the second request |
| D26 | An action belongs to the worker carrying it out ([ADR 0016](adr/0016-an-action-belongs-to-the-worker-carrying-it-out.md)) | a second worker's `recover()` resent a call the first was still sending | a journal gets a `.workers` folder of lock files, and must be on a local disk |
| D27 | Calls for one action take turns, and calls for other actions run at the same time ([ADR 0017](adr/0017-calls-for-one-action-take-turns.md)) | one slow call held up every other tool call, and every client of the proxy | tools may be called from several threads at once, for different actions |
| D28 | Redacted arguments stay in memory, and pruning never reuses a key ([ADR 0018](adr/0018-redacted-arguments-and-pruning.md)) | secrets sat in a journal file that only grew | an action missing its redacted arguments after a crash goes to a person |
| D29 | Tell a person at once, and let the proxy connect again ([ADR 0019](adr/0019-alerts-and-reconnecting.md)) | escalations waited unseen; a server restart stopped the proxy | an alert can be lost, the journal keeps the action; a reconnected server starts a new session |

## 11. Known limits

- The guard is only as safe as the tool contract. After an unknown outcome, `Blind` tools need a person. We report how often that happens.
- Checking cannot guarantee exactly-once behaviour without a known delay bound (Li, 2026). A `Lookup` tool that allows a resend relies on the declared settle time; when real delays exceed it (F3 tails, F8, F9), duplicates can still happen, and the lab measures how often. The default does not resend. Lookup lag (F8) is caught when the lookup reports how recent it is (`as_of_field`).
- No client-side guard stops the network delivering a request twice to a tool without keys (F5). Only the server can.
- In one study, duplicates were about two-thirds of harmful recoveries. The rest, such as wrong first-time writes and deletions, are out of scope (Trofimov and Novikov, 2026).
- The shop is simulated. Its faults follow common failure types; they are not measured from a real system.
- Only local models of 3 to 8 billion parameters are tested. Results may not hold for larger models; published work covers those.
- MCP proxy: the protocol gives no call ID that survives a re-run, so a client framework that runs a step again makes a new request.
- MCP proxy: if the MCP client gives up on a call while the proxy is still waiting, the client and the guard can disagree about what the model saw. The MCP protocol has no "definitely rejected" status, so the proxy relies on the `rejected:` convention.

## 12. Stack

Python 3.11+ standard library for the guard, the lab, the experiments, the report and the inspector (SQLite, `tomllib`, `urllib` for Ollama). Optional: the official `mcp` package for the MCP proxy and shop, and `langgraph` for the LangGraph node. Development: uv, pytest, Hypothesis, ruff, mypy (strict), GitHub Actions.

## References

- Li, J. (2026). *Where Does Exactly-Once Live? Model, Harness, and Tool-Contract Effects on Duplicate Side Effects in LLM Agents.* [arXiv:2609.29095](https://arxiv.org/abs/2609.29095)
- Trofimov, A. and Novikov, B. (2026). *Agent Recovery Gone Wrong: Measuring Harm Beyond Duplicate Calls.* [arXiv:2611.31554](https://arxiv.org/abs/2611.31554)
- *Idempotency Is Not Recovery: A Fault-Injection Study of Language-Model Agent Tool Actions* (2026). [arXiv:2611.23353](https://arxiv.org/abs/2611.23353)
- *Verified Tool Calls Improve LLM Agent Reliability Under Non-Atomic Failures* (2026). [arXiv:2608.02645](https://arxiv.org/abs/2608.02645)
- Liu, Y., Liu, Y. and Lu, Q. (2026). *RetryBench: Separating Retry Permission from Recovery Outcomes in GPT Tool Use.* [arXiv:2610.15884](https://arxiv.org/abs/2610.15884)
- IdempotencyBench. [github.com/gssanjana4/idempotencybench](https://github.com/gssanjana4/idempotencybench)
- faultline. [github.com/pritichaudhariii/faultline](https://github.com/pritichaudhariii/faultline)
