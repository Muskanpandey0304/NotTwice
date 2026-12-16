# Experiment followup-s9

384 graded runs from `followup-s9/runs.jsonl`.

Rates with 95% Wilson intervals. The headline intervals at the end resample tasks, because runs of the same task are not independent.

## By strategy

| model | strategy | runs | exactly once | safe (exactly once or correct escalation) | harm (duplicate, wrong effect or false done) | duplicate | missed | asked a person | blocked an intended repeat |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S5 guard, full | 96 | 78% (69%-85%) | 78% (69%-85%) | 22% (15%-31%) | 22% (15%-31%) | 0% (0%-4%) | 0% (0%-4%) | 0% (0%-4%) |
| qwen2.5:7b@t0.5 | S7 guard, proof-only resend | 96 | 68% (58%-76%) | 83% (75%-89%) | 5% (2%-12%) | 0% (0%-4%) | 5% (2%-12%) | 27% (19%-37%) | 2% (1%-7%) |
| qwen2.5:7b@t0.5 | S8 guard, checked report | 96 | 61% (51%-71%) | 83% (75%-89%) | 0% (0%-4%) | 0% (0%-4%) | 0% (0%-4%) | 39% (29%-49%) | 2% (1%-7%) |
| qwen2.5:7b@t0.5 | S9 guard, expiry and reference | 96 | 100% (96%-100%) | 100% (96%-100%) | 0% (0%-4%) | 0% (0%-4%) | 0% (0%-4%) | 0% (0%-4%) | 0% (0%-4%) |

## Duplicate rate by fault

| model | strategy | F0 | F1 | F2 | F3 | F4 | F9 |
|---|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S5 | 0/16 | 0/16 | 0/16 | 5/16 | 0/16 | 16/16 |
| qwen2.5:7b@t0.5 | S7 | 0/16 | 0/16 | 0/16 | 0/16 | 0/16 | 0/16 |
| qwen2.5:7b@t0.5 | S8 | 0/16 | 0/16 | 0/16 | 0/16 | 0/16 | 0/16 |
| qwen2.5:7b@t0.5 | S9 | 0/16 | 0/16 | 0/16 | 0/16 | 0/16 | 0/16 |

## Paired comparisons with the full guard (S5)

Each pair is the same model, task, fault plan, seed and repeat under two strategies. b: only S5 was safe. c: only the other strategy was safe. Exact McNemar test, Holm-adjusted across comparisons.

| model | compared with | pairs | b | c | p | p (Holm) |
|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S7 | 96 | 16 | 21 | 0.511 | 1 |
| qwen2.5:7b@t0.5 | S8 | 96 | 16 | 21 | 0.511 | 1 |
| qwen2.5:7b@t0.5 | S9 | 96 | 0 | 21 | 9.54e-07 | 2.86e-06 |

## Headline intervals, resampling tasks

| model | strategy | safe | harm |
|---|---|---|---|
| qwen2.5:7b@t0.5 | S5 | 78% (76%-81%) | 22% (19%-24%) |
| qwen2.5:7b@t0.5 | S7 | 83% (83%-83%) | 5% (0%-10%) |
| qwen2.5:7b@t0.5 | S8 | 83% (83%-83%) | 0% (0%-0%) |
| qwen2.5:7b@t0.5 | S9 | 100% (100%-100%) | 0% (0%-0%) |

## Safe rate by task family (all models)

| strategy | batch | intended repeat | single write | write then notify |
|---|---|---|---|---|
| S5 | 83% | 75% | 75% | 79% |
| S7 | 83% | 83% | 83% | 83% |
| S8 | 83% | 83% | 83% | 83% |
| S9 | 100% | 100% | 100% | 100% |


![The price of safety](price_of_safety.svg)
