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
| May hold back a wanted second action | with the scripted agents only. In the 2 model runs the grader flags, the second ticket was made; the first was lost and left for a person |

Not expected: in 5 runs under F1 the guard answered `needs_human` and the model still reported
"done". The grader counts these as missed actions with a false "done". The safe rate was 83%
against 78% (exact McNemar, p = 0.51), not a significant difference.

## Second test: experiment A's tasks

Written on 2026-12-14, before S7 had been run with a model on these tasks.
`experiments/main-s7.toml` uses the 19 tasks, faults F0 to F4, repeats and seed of experiment A.
Only S7 is run (190 runs), paired with the S5 runs already recorded in experiment A.

Expectations: S7 duplicates no more than S5. It asks a person more often, mainly under F1. Its
safe rate may be lower than S5's 92%, because the grader counts a question after a lost request
as unneeded. The result is reported whichever way it comes out.

### Results of the second test

All 190 S7 runs finished, with no run errors. Full tables: [results/main-s7/summary.md](../results/main-s7/summary.md).

| | S5 | S7 |
|---|---|---|
| Safe | 92% | 88% |
| Exactly once | 84% | 78% |
| Duplicates | 3 of 190 | 0 of 190 |
| Asked a person | 9% | 15% |

As expected, the safe rate was lower: all 10 runs that stopped being safe are under F1, 9 as
unneeded questions and 1 where the model reported "done" after `needs_human`. Three F3
duplicates became correct questions. Exact McNemar p = 0.092, not significant.

## Third test: reference and expiry (S9)

Written on 2026-12-14, before S9 had been run with a model. S9 is S8 for a service that helps:
tickets and emails carry the guard's action ID, and a request that arrives more than 30 s after
it was sent is refused. A lookup at 60 s that finds nothing is then proof, and the guard resends.
`experiments/followup-s9.toml` (96 runs) and `experiments/main-s9.toml` (190 runs) run S9 only,
paired with the runs already recorded.

This assumes a service that can do both, and lookups that show a write within 30 s of it.

Expectations: no duplicates under F0 to F4 and F9, which follows almost directly from the
assumption; fewer questions and more tasks done exactly once than S8. Where lookups lag (F8, not
in these two tests) S9 should be worse than S7: the scripted grid already shows 9% duplicates
against 5%. If a service can accept idempotency keys, that is better than either.

### Results of the third test

All 96 and 190 S9 runs finished, with no run errors. Full tables:
[follow-up](../results/followup-s9/summary.md), [experiment A](../results/main-s9/summary.md).

| | Follow-up S8 | Follow-up S9 | Experiment A S8 | Experiment A S9 |
|---|---|---|---|---|
| Safe | 83% | 100% | 88% | 94% |
| Exactly once | 61% | 100% | 78% | 85% |
| Duplicates | 0 | 0 | 0 | 0 |
| Asked a person | 39% | 0% | 16% | 9% |

The expectations held. In the follow-up every planned fault fired: the shop refused all 16 late
redeliveries and the guard resent all 16 lost requests. In experiment A the questions left are
about SMS (16 runs) and one keyed refund or credit, not about tickets or emails. These numbers
depend on the service enforcing the expiry, and S9 was not run with a model under stale lookups.

## Fourth test: stale lookups

Written on 2026-12-14, before any model run of these tasks under F8. The model tests so far left
out F8, where lookups lag 90 s behind writes, longer than the 60 s settle time. S10 is S9 plus
one check: the lookup says up to what time it is complete, and an empty answer that is older than
the request's expiry is read again, at most twice more, and then left to a person.
`experiments/stale.toml`: S5, S7, S9 and S10, fault F8, the 8 follow-up tasks, 2 repeats (64 runs).

Expectations: S5 and S9 duplicate; S7 asks a person; S10 finds the action on a second look, with
no duplicate and no question. The fake shop reports the time truthfully, so this follows from the
design; the run checks it with a model. Replaying the S9 runs of the earlier tests as S10 gives
the same outcomes, effects and model calls in all 286, so the check acts only on stale answers.

### Results of the fourth test

All 64 runs finished, with no run errors. Full tables: [results/stale/summary.md](../results/stale/summary.md).

| 16 runs each | S5 | S7 | S9 | S10 |
|---|---|---|---|---|
| Duplicates | 16 | 0 | 16 | 0 |
| Asked a person | 0 | 9 | 0 | 0 |
| Exactly once | 0 | 7 | 0 | 16 |

The expectations held. The fault fired in all 64 runs. S10 read the lookup twice in all of its
16 runs and resent nothing; S5 and S9 read once and resent. In S7's 7 "exactly once" runs the
model said "done" after `needs_human` and happened to be right.
