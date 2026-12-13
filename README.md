# NotTwice

[![ci](https://github.com/Muskanpandey0304/NotTwice/actions/workflows/ci.yml/badge.svg)](https://github.com/Muskanpandey0304/NotTwice/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow.svg)](LICENSE)
![Python 3.11 | 3.12](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)
[![Run inspector](https://img.shields.io/badge/run%20inspector-live-brightgreen)](https://muskanpandey0304.github.io/NotTwice/)

Stops AI agents from doing the same action twice when a tool call fails, and measures what that safety costs.

> **Status:** the guard, the lab, the tests and the tooling are built. The experiments with local models have not been run yet, so the numbers below come from scripted agents, not from a model.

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

- **The guard** (`nottwice.core`, standard library only). Before an action is sent, it is committed to a SQLite journal. If the outcome is unknown, the guard settles it as the tool allows: retry with the same key, wait and look it up, or ask a person. A crash in the middle is recovered from the journal.
- **The retry-or-repeat rule.** A call counts as a retry of an earlier one only if this agent session hasn't yet been told the earlier one was done. So "retry after a timeout" is caught, while "give two credits" still gives two.
- **The lab.** A simulated shop with 8 tools of 4 kinds (keyed, lookup, blind, naturally safe), 10 fault types (lost requests, lost replies, late commits, false errors, double delivery, partial batches, crashes, stale lookups), a simulated clock, 24 tasks (5 held out), 7 strategies, and a grader that reads what really happened. There is no LLM judge.
- **Local models only.** The agent runs on Ollama (qwen2.5:7b, llama3.1:8b, llama3.2:3b). Every model response is recorded, so any run can be replayed exactly without a GPU.
- **Two ways to use it.** Guard your own Python functions, or put the guard in front of any MCP server with `nottwice mcp-proxy`.

## Results so far: scripted agents

These come from a deterministic scripted agent that retries after any unclear result, run on every development task and fault (F0 to F8). They show what each strategy can and cannot do mechanically. **They are not model results.**

| Strategy | Exactly once | Safe* | Duplicate | Asked a person | Blocked an intended repeat |
|---|---|---|---|---|---|
| S0 plain agent | 42% | 42% | 58% | 0% | 0% |
| S2 blind retries | 42% | 42% | 58% | 0% | 0% |
| S3 keys only | 63% | 63% | 37% | 0% | 0% |
| S4 guard, content identity | 70% | 77% | 9% | 7% | 14% |
| **S5 guard, full** | **83%** | **90%** | **10%** | 7% | **0%** |

\*Safe = exactly once, or correctly asked a person when nobody could tell what happened.

S5's remaining duplicates are the cases the architecture says no client-side guard can prevent: the network delivering a request twice to a tool without keys, and lookups slower than the tool's declared settle time. Regenerate this table with `nottwice grid`; CI fails if any count changes.

## Quick start

Requires [uv](https://docs.astral.sh/uv/). For the model runs, [Ollama](https://ollama.com) with a model pulled.

```
uv sync                                    # no runtime packages needed
uv run nottwice demo                      # the comparison above
uv run nottwice grid                      # every strategy x fault x task, scripted, in seconds
uv run nottwice inspector                 # site/index.html: browse runs side by side
uv run nottwice check-ollama llama3.2:3b  # one task on a local model
uv run nottwice run experiments/pilot.toml          # ~20 runs per model; then the real experiments
uv run nottwice reproduce results/pilot             # replay every recorded run; outcomes must match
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
```

Or with any MCP server, with no change to the client or the server (`uv sync --extra mcp`):

```
uv run nottwice mcp-proxy --contracts examples/shop_contracts.toml -- <command that starts the MCP server>
```

## How it's tested

- Unit tests for every contract, the retry-or-repeat rule, the journal, the shop, every fault, the grader and the statistics.
- Property-based tests (Hypothesis) on random tasks, faults, seeds and agents. They check that the guard never makes a wrong effect, never sends a blind action twice, only duplicates where no guard could stop it, and always leaves every action settled.
- A crash at every point of the protocol, for every task.
- A golden scripted grid of about 2,000 runs, with exact outcome counts stored.
- End to end over MCP: a naive client refunds twice against the shop, and once through the proxy.
- ruff, mypy in strict mode, and CI on Python 3.11 and 3.12.

## Design and method

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how it works, and why.
- [docs/PREREGISTRATION.md](docs/PREREGISTRATION.md): hypotheses and the analysis plan, committed before the experiments.
- [docs/adr/](docs/adr/): decisions made along the way.

## Limits

- The guard is only as safe as the tool's contract. After an unclear outcome, a tool with no key and no lookup needs a person.
- Checking cannot guarantee exactly-once behaviour without a known bound on delays. When real delays exceed the declared settle time, duplicates still happen, and the lab measures how often.
- The shop is simulated, and only local models of 3 to 8 billion parameters are tested.

## Prior work

This project builds on Li (2026), [*Where Does Exactly-Once Live?*](https://arxiv.org/abs/2609.29095); Trofimov and Novikov (2026), [*Agent Recovery Gone Wrong*](https://arxiv.org/abs/2611.31554); [IdempotencyBench](https://github.com/gssanjana4/idempotencybench); and [faultline](https://github.com/pritichaudhariii/faultline). The guard, the fault sandbox and the finding that request IDs help are not new. What this project adds is a measurement of telling retries from intended repeats, of what safety costs in escalations and missed actions, and of how this changes on small local models. The full list is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#references).

## License

MIT. See [LICENSE](LICENSE).
