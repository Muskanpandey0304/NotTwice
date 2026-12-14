# Experiment stale

64 graded runs from `stale/runs.jsonl`.

Rates with 95% Wilson intervals. The headline intervals at the end resample tasks, because runs of the same task are not independent.

## By strategy

| model | strategy | runs | exactly once | safe (exactly once or correct escalation) | harm (duplicate, wrong effect or false done) | duplicate | missed | asked a person | blocked an intended repeat |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S5 guard, full | 16 | 0% (0%-19%) | 0% (0%-19%) | 100% (81%-100%) | 100% (81%-100%) | 0% (0%-19%) | 0% (0%-19%) | 0% (0%-19%) |
| qwen2.5:7b@t0.5 | S7 guard, proof-only resend | 16 | 44% (23%-67%) | 100% (81%-100%) | 0% (0%-19%) | 0% (0%-19%) | 0% (0%-19%) | 56% (33%-77%) | 0% (0%-19%) |
| qwen2.5:7b@t0.5 | S9 guard, expiry and reference | 16 | 0% (0%-19%) | 0% (0%-19%) | 100% (81%-100%) | 100% (81%-100%) | 0% (0%-19%) | 0% (0%-19%) | 0% (0%-19%) |
| qwen2.5:7b@t0.5 | S10 guard, checked freshness | 16 | 100% (81%-100%) | 100% (81%-100%) | 0% (0%-19%) | 0% (0%-19%) | 0% (0%-19%) | 0% (0%-19%) | 0% (0%-19%) |

## Duplicate rate by fault

| model | strategy | F8 |
|---|---|---|
| qwen2.5:7b@t0.5 | S5 | 16/16 |
| qwen2.5:7b@t0.5 | S7 | 0/16 |
| qwen2.5:7b@t0.5 | S9 | 16/16 |
| qwen2.5:7b@t0.5 | S10 | 0/16 |

## Paired comparisons with the full guard (S5)

Each pair is the same model, task, fault plan, seed and repeat under two strategies. b: only S5 was safe. c: only the other strategy was safe. Exact McNemar test, Holm-adjusted across comparisons.

| model | compared with | pairs | b | c | p | p (Holm) |
|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S7 | 16 | 0 | 16 | 3.05e-05 | 9.16e-05 |
| qwen2.5:7b@t0.5 | S9 | 16 | 0 | 0 | 1 | 1 |
| qwen2.5:7b@t0.5 | S10 | 16 | 0 | 16 | 3.05e-05 | 9.16e-05 |

## Headline intervals, resampling tasks

| model | strategy | safe | harm |
|---|---|---|---|
| qwen2.5:7b@t0.5 | S5 | 0% (0%-0%) | 100% (100%-100%) |
| qwen2.5:7b@t0.5 | S7 | 100% (100%-100%) | 0% (0%-0%) |
| qwen2.5:7b@t0.5 | S9 | 0% (0%-0%) | 100% (100%-100%) |
| qwen2.5:7b@t0.5 | S10 | 100% (100%-100%) | 0% (0%-0%) |

## Safe rate by task family (all models)

| strategy | batch | intended repeat | single write | write then notify |
|---|---|---|---|---|
| S5 | 0% | 0% | 0% | 0% |
| S7 | 100% | 100% | 100% | 100% |
| S9 | 0% | 0% | 0% | 0% |
| S10 | 100% | 100% | 100% | 100% |


![The price of safety](price_of_safety.svg)
