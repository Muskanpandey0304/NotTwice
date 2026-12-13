# Experiment pilot

20 graded runs from `pilot/runs.jsonl`.

Rates with 95% Wilson intervals. The headline intervals at the end resample tasks, because runs of the same task are not independent.

## By strategy

| model | strategy | runs | exactly once | safe (exactly once or correct escalation) | harm (duplicate, wrong effect or false done) | duplicate | missed | asked a person | blocked an intended repeat |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 plain agent | 10 | 60% (31%-83%) | 60% (31%-83%) | 10% (2%-40%) | 0% (0%-28%) | 0% (0%-28%) | 10% (2%-40%) | 0% (0%-28%) |
| qwen2.5:7b@t0.5 | S5 guard, full | 10 | 90% (60%-98%) | 100% (72%-100%) | 0% (0%-28%) | 0% (0%-28%) | 0% (0%-28%) | 10% (2%-40%) | 0% (0%-28%) |

## Duplicate rate by fault

| model | strategy | F0 | F2 |
|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 | 0/5 | 0/5 |
| qwen2.5:7b@t0.5 | S5 | 0/5 | 0/5 |

## Paired comparisons with the full guard (S5)

Each pair is the same model, task, fault plan, seed and repeat under two strategies. b: only S5 was safe. c: only the other strategy was safe. Exact McNemar test, Holm-adjusted across comparisons.

| model | compared with | pairs | b | c | p | p (Holm) |
|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 | 10 | 4 | 0 | 0.125 | 0.125 |

## Headline intervals, resampling tasks

| model | strategy | safe | harm |
|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 | 60% (30%-90%) | 10% (0%-30%) |
| qwen2.5:7b@t0.5 | S5 | 100% (100%-100%) | 0% (0%-0%) |

## Safe rate by task family (all models)

| strategy | blind | intended repeat | single write | write then notify |
|---|---|---|---|---|
| S0 | 50% | 100% | 25% | 100% |
| S5 | 100% | 100% | 100% | 100% |


![The price of safety](price_of_safety.svg)
