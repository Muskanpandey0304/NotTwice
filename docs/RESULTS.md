# Results

Every number here comes from `nottwice report` on the recorded runs in [results/](../results/), so nothing is copied by hand. The hypotheses and the analysis were [written down before the runs](PREREGISTRATION.md). For a short summary, see the [README](../README.md#results).

## Results: a local model

All model runs use `qwen2.5:7b` through Ollama (temperature 0.5) on a 4 GB laptop GPU. The hypotheses and analysis were [written down before the runs](PREREGISTRATION.md). *Safe* means the action happened exactly once, or the agent correctly asked a person. *Harm* means a duplicate, a wrong effect or a false "done".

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

![Harm against how often the agent asked a person](../results/main/price_of_safety.svg)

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

That failure led to one change, S7: when a lookup finds nothing, the guard asks a person instead of resending, because an empty lookup cannot show that the first request will never arrive. It was written after the held-out result, so it is not part of the pre-registered study ([plan and results](FOLLOWUP.md)). It was tested on 8 new tasks chosen to exercise this weakness, with faults F0 to F4 and F9 (192 runs).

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

The three duplicates went away. All 10 runs that stopped being safe were lost requests (F1), where S5's resend had worked and S7 asked instead; in one of them the model still reported "done". The difference in safe rate is not significant (p = 0.092). So S7 is the choice when a duplicate costs more than a question, and `on_not_found="resend"` is there for when it does not. [Full tables](../results/main-s7/summary.md).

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

Full tables: [follow-up](../results/followup-s8/summary.md), [first test](../results/main-s8/summary.md).

### When the service helps: expiry and reference

S7 asks about a lost request because it cannot tell it from a late one. S9 can, if the service does two things: store a reference the guard sends, so a lookup finds exactly this ticket or email, and refuse a request that arrives after its expiry. A lookup made after the expiry that finds nothing is then proof, and the guard resends ([ADR 0010](adr/0010-resend-after-an-expiry.md)).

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

Full tables: [follow-up](../results/followup-s9/summary.md), [first test](../results/main-s9/summary.md).

### A lookup that lags

S10 is S9 plus one check: the lookup says up to what time its answer is complete, and an empty answer older than the request's expiry is not trusted. The guard waits and reads again, and if no answer is recent enough it asks a person ([ADR 0011](adr/0011-trust-only-a-recent-empty-lookup.md)). It was tested under stale lookups (F8, writes show up 90 s late) on the 8 follow-up tasks, 16 runs per strategy.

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

Full tables: [results](../results/stale/summary.md).

### What it costs

After an unclear outcome on a tool with no key and no lookup (SMS here), S5 asked a person in 16 of 16 runs and never sent twice. Blind retries, the one strategy that never asks, sent twice in 12 of the same 16.

### What was not run

The comparison across model sizes (`llama3.1:8b`, `llama3.2:3b`) was dropped to save GPU time, so nothing here says how the guard does on other models. The summaries and per-run rows are in [results/](../results/).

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

## How it's tested

- Unit tests for every contract, the retry-or-repeat rule, the journal, the shop, every fault, the grader and the statistics.
- Property-based tests (Hypothesis) on random tasks, faults, seeds and agents. They check that the guard never makes a wrong effect, never sends a blind action twice, only duplicates where no guard could stop it, and always leaves every action settled.
- A crash at every point of the protocol, for every task.
- A golden scripted grid of about 2,000 runs, with exact outcome counts stored.
- End to end over MCP: a naive client refunds twice against the shop, and once through the proxy.
- LangGraph, run for real: after an interrupt, a retry, a crash, a restart and from an earlier checkpoint, a plain `ToolNode` refunds twice and the guarded node once.
- ruff, mypy in strict mode, and CI on Python 3.11 and 3.12.
