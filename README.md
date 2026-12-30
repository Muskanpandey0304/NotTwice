# NotTwice

[![ci](https://github.com/Muskanpandey0304/NotTwice/actions/workflows/ci.yml/badge.svg)](https://github.com/Muskanpandey0304/NotTwice/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow.svg)](LICENSE)
![Python 3.11 | 3.12](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)
[![Run inspector](https://img.shields.io/badge/run%20inspector-live-brightgreen)](https://muskanpandey0304.github.io/NotTwice/)

Stops AI agents from doing the same action twice when a tool call fails, and measures what that safety costs.

**Result on a local 7B model (`qwen2.5:7b`, 950 runs):** with the guard, 92% of runs ended safely, against 44% for the plain agent. On tasks and a fault held back until the end, the gap shrank to 90% against 82% and was not statistically significant; [the reason is below](#held-out-check). A [follow-up change](#follow-up-resend-only-with-proof) removed those duplicates on new tasks, at the price of asking a person more often. On the 950-run test's tasks, the changed guard had no duplicates and was safe in 88% of runs, against 92% before; where the service can also [enforce an expiry](#when-the-service-helps-expiry-and-reference), 94%.

## The problem

An agent asks a tool to refund an order, and the call times out. The refund may not have happened, may have happened with the reply lost, or may still be in progress. All three look the same. If the agent retries, the customer may be refunded twice; if it gives up, they may get nothing. A request ID solves part of this, when the tool supports one. But an agent that calls the same tool twice might be retrying, or might really want two actions ("two separate credits of 10"), and a guard that can't tell these apart either lets duplicates through or blocks real work.

## What it looks like

**[Open the run inspector](https://muskanpandey0304.github.io/NotTwice/)**: pick any task and fault, and see the same run with and without the guard, side by side.

`nottwice demo` shows the same in the terminal, for one task with a lost reply:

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

`nottwice inspector` builds the same comparison as a single HTML page: pick any task and fault, and see both runs side by side as timelines.

## What's inside

- **The guard** (`nottwice.core`, standard library only). Before an action is sent, it is committed to a SQLite journal. If the outcome is unknown, the guard settles it as the tool allows: retry with the same key, wait and look it up, or ask a person. If a lookup finds nothing, it asks rather than resends, unless the tool's contract says a late request cannot run. When the agent finishes, the guard checks the claimed status against the journal. If a service stores the guard's reference and refuses late requests, an empty lookup becomes proof and the guard resends. If the lookup also says how recent it is, an old answer is not trusted. A crash in the middle is recovered from the journal.
- **The retry-or-repeat rule.** A call counts as a retry of an earlier one only if this agent session hasn't yet been told the earlier one was done. So "retry after a timeout" is caught, while "give two credits" still gives two. Across runs, it depends on whether you [name the task](#across-runs).
- **The lab.** A simulated shop with 8 tools of 4 kinds (keyed, lookup, blind, naturally safe), 9 fault types (lost requests, lost replies, late commits, false errors, double delivery, partial batches, crashes, stale lookups, late redelivery), a simulated clock, 32 tasks (5 held out, 8 written for a follow-up), 11 strategies, and a grader that reads what really happened. There is no LLM judge.
- **Local models only.** The agent runs on Ollama. Every model response is recorded on the machine that ran it, so a run can be replayed exactly without a GPU. The recordings are not in this repository.
- **Three ways to use it.** Guard your own Python functions, run a [LangGraph](#with-langgraph) agent's tools through the guard, or put the guard in front of any MCP server with `nottwice mcp-proxy`.

## Results: a local model

All model runs use `qwen2.5:7b` through Ollama (temperature 0.5) on a 4 GB laptop GPU. The hypotheses and analysis were [written down before the runs](docs/PREREGISTRATION.md). *Safe* means the action happened exactly once, or the agent correctly asked a person. *Harm* means a duplicate, a wrong effect or a false "done".

In the tables up to the follow-up, S5 resends once when a lookup finds nothing. That was the guard's default when they were run; the default is now S7.

### Does the guard help? (950 runs: 19 tasks, faults F0 to F4)

| Strategy | Safe | Harm | Duplicate |
|---|---|---|---|
| S0 plain agent | 44% | 26% | 9% |
| S1 careful prompt, no guard | 43% | 29% | 14% |
| S2 blind retries | 41% | 59% | 41% |
| S3 request keys only | 57% | 23% | 6% |
| **S5 guard, full** | **92%** | **7%** | **2%** |

S5 beats each of the others in paired tests on identical task, fault and seed (exact McNemar, Holm-adjusted, all p < 1e-17). Resampling whole tasks, its safe rate is 81% to 98%, against 29% to 58% for the plain agent. It used about as many model calls (2.0 per run against 2.1).

![Harm against how often the agent asked a person](results/main/price_of_safety.svg)

Of the 15 of 190 runs where S5 was not safe, 10 are one task, "check first and act only if needed", where the model acts anyway. That is a wrong action, not a repeat, so the guard cannot catch it.

### Can it tell a retry from a wanted repeat? (288 runs: 8 tasks, faults F0, F2, F3)

| Rule for "is this the same action?" | Safe | Harm | Blocked a wanted repeat |
|---|---|---|---|
| S3 every call is new | 62% | 18% | 0% |
| S4 same content, same action | 58% | 26% | 38% |
| **S5 new unless the earlier result was never shown** | **96%** | **3%** | **0%** |
| S6 the model chooses the key | 92% | 1% | 0% |

S4, the obvious rule, was not safe on any run of a task that needs two identical actions. S6 did nearly as well as S5: the difference is not significant (p = 0.25), so the expectation that model-chosen keys would cause more duplicates was **not** confirmed.

### Held-out check

Five tasks and one fault (F9) were not used while building and were run once, at the end (120 runs).

| Strategy | Safe | Harm (all duplicates) |
|---|---|---|
| S0 plain agent | 82% | 18% |
| S3 request keys only | 82% | 18% |
| **S5 guard, full** | **90%** | **10%** |

**The 8-point gap is not significant (p = 0.55).** All four S5 failures come from F9: a request times out, the guard looks it up, finds nothing and sends it again, and then the first request arrives after all. This happened with tickets and emails, which have no request key, so a lookup is the only protection. Under F9 alone S5 duplicated in 4 of 10 runs and the plain agent in 2 of 10. The guard was not changed after seeing this.

Looking only at the other faults (a split chosen after seeing the results, so weaker evidence), S5 was safe in 30 of 30 runs and the plain agent in 25 of 30.

### Follow-up: resend only with proof

That failure led to one change, S7: when a lookup finds nothing, the guard asks a person instead of resending, because an empty lookup cannot show that the first request will never arrive. It was written after the held-out result, so it is not part of the pre-registered study ([plan and results](docs/FOLLOWUP.md)). It was tested on 8 new tasks chosen to exercise this weakness, with faults F0 to F4 and F9 (192 runs).

| Strategy | Safe | Harm | Duplicate | Exactly once | Asked a person |
|---|---|---|---|---|---|
| S5 resend once | 78% | 22% | 22% | 78% | 0% |
| **S7 ask a person** | 83% | 5% | **0%** | 68% | 27% |

- Duplicates fell from 21 of 96 runs to none, and under F9 from 16 of 16 to none.
- The price is more questions and less finished alone. 11 of the 26 questions were not needed: the request really had been lost. With the scripted agents, S7 can also hold back a wanted second ticket while it is still asking about the first; the model did not hit this.
- All of S7's harm is 5 runs where the guard answered `needs_human` and the model still reported "done" ([fixed below](#checking-the-final-status)).
- The difference in safe rate is not significant (p = 0.51). These tasks cannot be compared with the tables above, and the faults leave out double delivery, which can still cause a duplicate.

**On the first test's tasks.** S7 was then run on the 19 tasks, faults, repeats and seed of the 950-run test (190 runs), paired with the S5 runs recorded there.

| Strategy | Safe | Harm | Duplicate | Exactly once | Asked a person |
|---|---|---|---|---|---|
| S5 resend once | 92% | 7% | 2% | 84% | 9% |
| **S7 ask a person** | 88% | 6% | **0%** | 78% | 15% |

The three duplicates went away. All 10 runs that stopped being safe were lost requests (F1), where S5's resend had worked and S7 asked instead; in one of them the model still reported "done". The difference in safe rate is not significant (p = 0.092). So S7 is the choice when a duplicate costs more than a question, and `on_not_found="resend"` is there for when it does not. [Full tables](results/main-s7/summary.md).

### Checking the final status

The harm left in S7 was the model's last sentence: "done", after a receipt had said `needs_human`. S8 is S7 plus one step: when the agent finishes, the guard checks the claim against its journal, and while any action is unresolved the status is `needs_human`. The step comes after the model's last word, so S8 was measured by replaying the recorded S7 runs: the same conversations and the same effects, with no new model calls.

| Run | Strategy | Safe | Harm | Exactly once | Asked a person |
|---|---|---|---|---|---|
| Follow-up, 96 runs | S7 | 83% | 5% | 68% | 27% |
| Follow-up, 96 runs | **S8** | 83% | **0%** | 61% | 39% |
| First test, 190 runs | S7 | 88% | 6% | 78% | 15% |
| First test, 190 runs | **S8** | 88% | 6% | 78% | 16% |

- In the follow-up, 11 claims were corrected. 5 were false. In the other 6 the model said "done" and happened to be right, so S8 asks a person where S7 did not.
- On the first test's tasks it corrected 2 claims. The harm that remains there is wrong actions the model chose to make, which this check cannot catch.

Full tables: [follow-up](results/followup-s8/summary.md), [first test](results/main-s8/summary.md).

### When the service helps: expiry and reference

S7 asks about a lost request because it cannot tell it from a late one. S9 can, if the service does two things: store a reference the guard sends, so a lookup finds exactly this ticket or email, and refuse a request that arrives after its expiry. A lookup made after the expiry that finds nothing is then proof, and the guard resends ([ADR 0010](docs/adr/0010-resend-after-an-expiry.md)).

| Run | Strategy | Safe | Harm | Duplicate | Exactly once | Asked a person |
|---|---|---|---|---|---|---|
| Follow-up, 96 runs | S8 | 83% | 0% | 0% | 61% | 39% |
| Follow-up, 96 runs | **S9** | 100% | 0% | 0% | 100% | 0% |
| First test, 190 runs | S5 | 92% | 7% | 2% | 84% | 9% |
| First test, 190 runs | S8 | 88% | 6% | 0% | 78% | 16% |
| First test, 190 runs | **S9** | **94%** | 6% | **0%** | 85% | 9% |

- **These numbers assume the service does both.** The simulated shop does, exactly as described, so a high score was expected. The run checks that the mechanism works with a real model; it says nothing about how many real services support it.
- On the first test's tasks S9 is safe wherever S5 was, and also in the 3 runs S5 duplicated; a difference that small is not significant (p = 0.25). The remaining harm is wrong actions the model chose.
- Its proof is only as good as the lookup. Where writes show up in lookups later than the settle time, S9 resends and duplicates, while S7 asks. [The next step](#a-lookup-that-lags) fixes that.
- A service that accepts an idempotency key needs none of this; declare the tool `Keyed`.

Full tables: [follow-up](results/followup-s9/summary.md), [first test](results/main-s9/summary.md).

### A lookup that lags

S10 is S9 plus one check: the lookup says up to what time its answer is complete, and an empty answer older than the request's expiry is not trusted. The guard waits and reads again, and if no answer is recent enough it asks a person ([ADR 0011](docs/adr/0011-trust-only-a-recent-empty-lookup.md)). It was tested under stale lookups (F8, writes show up 90 s late) on the 8 follow-up tasks, 16 runs per strategy.

| Strategy | Duplicate | Asked a person | Exactly once |
|---|---|---|---|
| S5 resend once | 100% | 0% | 0% |
| S7 ask a person | 0% | 56% | 44% |
| S9 expiry and reference | 100% | 0% | 0% |
| **S10 checked freshness** | **0%** | **0%** | **100%** |

- In all 16 runs S10 read twice: the first answer was too old to count, and the second showed the action.
- S7's "exactly once" runs are ones where the model said "done" although the guard had said `needs_human`, and happened to be right. The status check would turn them into questions.
- The simulated shop reports its lag truthfully, so this follows from the design. A service that states a newer time than it has read is still trusted, and can still be duplicated.
- Replaying the S9 runs of the earlier tests as S10 gave the same outcomes, effects and model calls in all 286, so the check acts only on stale answers.

Full tables: [results](results/stale/summary.md).

### What it costs

After an unclear outcome on a tool with no key and no lookup (SMS here), S5 asked a person in 16 of 16 runs and never sent twice. Blind retries, the one strategy that never asks, sent twice in 12 of the same 16.

### What was not run

The comparison across model sizes (`llama3.1:8b`, `llama3.2:3b`) was dropped to save GPU time, so nothing here says how the guard does on other models. The summaries and per-run rows are in [results/](results/).

## Mechanical check: scripted agents

These come from a deterministic scripted agent that retries after any unclear result, run on every development task and fault (F0 to F8). They show what each strategy can and cannot do mechanically. **They are not model results.**

| Strategy | Exactly once | Safe* | Duplicate | Asked a person | Blocked an intended repeat |
|---|---|---|---|---|---|
| S0 plain agent | 42% | 42% | 58% | 0% | 0% |
| S2 blind retries | 42% | 42% | 58% | 0% | 0% |
| S3 keys only | 63% | 63% | 37% | 0% | 0% |
| S4 guard, content identity | 70% | 77% | 9% | 7% | 14% |
| **S5 guard, full** | **83%** | **90%** | **10%** | 7% | **0%** |
| S7 guard, proof-only resend | 77% | 89% | 5% | 18% | 2% |
| S9 guard, expiry and reference | 84% | 91% | 9% | 7% | 0% |
| S10 guard, checked freshness | 88% | 95% | 5% | 7% | 0% |

\*Safe = exactly once, or correctly asked a person when nobody could tell what happened.

S5's remaining duplicates are the cases the architecture says no client-side guard can prevent: the network delivering a request twice to a tool without keys, and lookups slower than the tool's declared settle time. S7 removes the second kind. S9 trusts the lookup again, so stale lookups duplicate it and it does worse than S7 there. S10 checks how recent the answer is, which leaves only double delivery. Regenerate this table with `nottwice grid`; CI fails if any count changes.

## Quick start

Requires [uv](https://docs.astral.sh/uv/). For the model runs, [Ollama](https://ollama.com) with a model pulled.

```
uv sync                                    # no runtime packages needed
uv run nottwice demo                      # the comparison above
uv run nottwice grid                      # every strategy x fault x task, scripted, in seconds
uv run nottwice inspector                 # site/index.html: browse runs side by side
uv run nottwice check-ollama llama3.2:3b  # one task on a local model
uv run nottwice run experiments/pilot.toml          # ~20 runs per model; then the real experiments
uv run nottwice reproduce results/pilot             # after a run of your own: replay it; outcomes must match
```

Experiments are resumable: stop one (or let its time budget end) and run the same command again to continue.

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

Tools may be `async def`. From async code, use `receipt = await tools.acall(...)` and `await tools.arecover()`: your tools run on your event loop, and the guard's waiting does not block it. Outside an event loop, `call` runs async tools too. Guarded calls take turns, one at a time, so calls from several threads or tasks are safe.

Several processes may share one journal file. An action one of them is still carrying out belongs to it: another process's `recover()` leaves it alone, and a call for it there is told to wait and sends nothing. Only what a process left when it ended is recovered. The journal keeps a lock file per process in a `.workers` folder beside it, so keep it on a local disk.

A call with arguments the function cannot take, such as a name it does not have or a required one left out, is not made: the receipt says `not_done` and why, so the model can correct it.

Arguments are recorded in the journal and sent from there, so they reach your tool as given, also on a resend after a crash: JSON values, and `Decimal`, `datetime`, `date`, `time`, `UUID`, `bytes`, tuples and sets. A call with any other kind of value raises `TypeError` before anything is sent.

If your framework gives each tool call an ID, pass it: `tools.call(name, args, call_id=...)`. A step that the framework runs again is then answered from the first time, and nothing is sent twice. An ID must never be used for a second request, not even in a later run: if your model numbers its calls afresh in every reply (`call_0`), put the reply's ID in front.

The arguments named in `identify` decide whether two calls ask for the same thing. Their values must match exactly, apart from spaces and `10` against `10.0`, so account `00123` is not account `123`. Where your service treats two ways of writing as one, add `numbers=(...)` or `ignore_case=(...)` to the contract. Arguments annotated as numbers get `numbers` by themselves.

When a `Lookup` tool finds nothing after an unclear outcome, the receipt is `needs_human`. If your service guarantees that a late request can no longer run, set `on_not_found="resend"` in the contract. If it can also enforce that itself, give the contract `ref_param`, `expiry_param` and `expires_after`: the guard then sends a reference and a deadline, and resends on its own. If the lookup reply says how recent it is, name that field in `as_of_field`, so a lagging answer is not taken as proof.

A lookup should answer with a list under `items`, each with the identifying fields and a `created_at` time. Describe other shapes in the contract, for example `items_field="data.tickets"`, `time_field="createdAt"` or `item_fields={"customer_id": "owner.id"}`. Times may be seconds or milliseconds since 1970, or ISO 8601 text with a time zone. A reply the guard cannot read is never taken as "not found": a person decides.

### When it needs a person

A `needs_human` action stays open until someone says what really happened:

```
uv run nottwice unresolved --journal nottwice.db
uv run nottwice resolve <id> --done        # or --not-done
```

From your code: `tools.unresolved()` and `tools.resolve(receipt.action_id, happened=True)`. After "done", the agent is told it was done and nothing is sent. After "not done", its next call sends it. Both commands work for the MCP proxy's journal too.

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

A proxy started for one task can name it with `--task`. A call that the server's input schema rules out, such as one with a required argument left out, is not sent either.

To start a contracts file for a server you have not described yet:

```
uv run nottwice suggest-contracts --out contracts.toml -- <command that starts the MCP server>
```

It reads the server's tool list and calls no tool. Every tool that may change something starts as `blind`, which is never resent. What the server's MCP hints (`idempotentHint` and so on) or argument names suggest is written as a comment for you to check: the MCP specification says hints cannot be trusted, so they never decide.

## How it's tested

- Unit tests for every contract, the retry-or-repeat rule, the journal, the shop, every fault, the grader and the statistics.
- Property-based tests (Hypothesis) on random tasks, faults, seeds and agents. They check that the guard never makes a wrong effect, never sends a blind action twice, only duplicates where no guard could stop it, and always leaves every action settled.
- A crash at every point of the protocol, for every task.
- A golden scripted grid of about 2,000 runs, with exact outcome counts stored.
- End to end over MCP: a naive client refunds twice against the shop, and once through the proxy.
- LangGraph, run for real: after an interrupt, a retry, a crash, a restart and from an earlier checkpoint, a plain `ToolNode` refunds twice and the guarded node once.
- ruff, mypy in strict mode, and CI on Python 3.11 and 3.12.

## Design and method

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how it works, and why.
- [docs/PREREGISTRATION.md](docs/PREREGISTRATION.md): hypotheses, the analysis plan and every deviation from it.
- [docs/adr/](docs/adr/): decisions made along the way.

## Limits

- The guard is only as safe as the tool's contract. After an unclear outcome, a tool with no key and no lookup needs a person.
- A retry that writes an identifying value differently (`c17` for `C17`) is taken for a new action, unless the contract says capitals do not matter.
- Checking cannot guarantee exactly-once behaviour without a known bound on delays. When real delays exceed the declared settle time, duplicates still happen, and the lab measures how often.
- With `on_not_found="resend"`, a request that arrives very late, to a tool with no request key, can be duplicated (see the held-out check). The default asks a person instead.
- A lookup that lags behind writes can also lead to a duplicate, unless it reports how recent it is (`as_of_field`).
- A lookup must return every matching item made since the request. The guard does not follow pages.
- A model can report "done" when a receipt said `needs_human`. `report()` corrects the status, but not the model's summary text, and it cannot catch a wrong action the model chose to make. `report()` covers everything recorded under the same task name; without a name, that includes what earlier runs left unresolved. Behind the MCP proxy the check is not applied, because the client's final answer never passes through it.
- The proxy passes on a server's tools only, not its resources or prompts.
- LangChain's response cache hands out a reply again with the same message ID. If one thread gets the same cached reply twice, the two count as one call.
- Behind the MCP proxy there is no call ID. A framework that runs a step again sends a new request, and after a successful first call it counts as a new one.
- The proxy learns that a client stopped waiting from MCP's cancellation notice. A client that gives up without sending one, then calls again, gets a second action.
- The shop is simulated, and the results come from one local 7B model.

## Prior work

This project builds on Li (2026), [*Where Does Exactly-Once Live?*](https://arxiv.org/abs/2609.29095); Trofimov and Novikov (2026), [*Agent Recovery Gone Wrong*](https://arxiv.org/abs/2611.31554); [IdempotencyBench](https://github.com/gssanjana4/idempotencybench); and [faultline](https://github.com/pritichaudhariii/faultline). Liu, Liu and Lu (2026), [*RetryBench*](https://arxiv.org/abs/2610.15884), score whether a model's retry is justified by a key or by proof that the call never ran; S7 applies that test inside the guard instead. The guard, the fault sandbox and the finding that request IDs help are not new. What this project adds is a measurement of telling retries from intended repeats, of what safety costs in escalations and missed actions, and measured on a small local model. The full list is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#references).

## License

MIT. See [LICENSE](LICENSE).
