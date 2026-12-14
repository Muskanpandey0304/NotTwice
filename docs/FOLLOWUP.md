# Follow-up: resend only with proof

Written on 2026-12-14, after the held-out run and before any model run of the tasks below.
This is a follow-up to a failure found on held-out material, so it is not part of the
pre-registered study and does not change its results.

## Why

All four failures of S5 in the held-out run had the same cause. A request timed out, the
lookup found nothing, the guard sent the request again, and the first one arrived later.
An empty lookup shows what has happened so far, not what will happen.

## Change under test

S7 is S5 with one difference: when a lookup finds nothing, the guard asks a person instead
of resending. Keyed and Natural tools are resent as before, and Blind tools already ask.

## Plan

`experiments/followup.toml`: `qwen2.5:7b`, S5 and S7, faults F0 to F4 and F9, the 8 new
tasks in `src/nottwice/bench/tasks/followup.toml`, 2 repeats (192 runs).

## Expectations

- S7 has fewer duplicates than S5.
- S7 asks a person more often, and finishes fewer tasks by itself.
- S7 may hold back a wanted second action after it has asked about the first.

Reported: duplicates, harm, how often a person was asked, and exactly once. The *safe* rate
is reported but is not the measure of success: the grader counts a question after a lost
request as unneeded, although the guard cannot tell a lost request from a late one.

## Results

Added after the run; the text above is as it was before it. Plan and results were committed together.
All 192 runs finished, with no run errors. Full tables: [results/followup/summary.md](../results/followup/summary.md).

| Expectation | Result |
|---|---|
| Fewer duplicates | yes: 21 of 96 (S5), 0 of 96 (S7) |
| More questions, fewer tasks finished alone | yes: asked in 26 runs against 0; exactly once 68% against 78% |
| May hold back a wanted second action | yes, in 1 run |

Not expected: in 5 runs under F1 the guard answered `needs_human` and the model still reported
"done". The grader counts these as missed actions with a false "done". The safe rate was 83%
against 78% (exact McNemar, p = 0.51), not a significant difference.
