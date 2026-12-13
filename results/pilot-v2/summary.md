# Experiment pilot

60 graded runs from `pilot/runs.jsonl`.

Rates with 95% Wilson intervals. The headline intervals at the end resample tasks, because runs of the same task are not independent.

## By strategy

| model | strategy | runs | exactly once | safe (exactly once or correct escalation) | harm (duplicate, wrong effect or false done) | duplicate | missed | asked a person | blocked an intended repeat |
|---|---|---|---|---|---|---|---|---|---|
| llama3.1:8b@t0.5 | S0 plain agent | 10 | 30% (11%-60%) | 30% (11%-60%) | 30% (11%-60%) | 20% (6%-51%) | 0% (0%-28%) | 0% (0%-28%) | 0% (0%-28%) |
| llama3.1:8b@t0.5 | S5 guard, full | 10 | 30% (11%-60%) | 30% (11%-60%) | 20% (6%-51%) | 0% (0%-28%) | 0% (0%-28%) | 0% (0%-28%) | 0% (0%-28%) |
| llama3.2:3b@t0.5 | S0 plain agent | 10 | 10% (2%-40%) | 10% (2%-40%) | 90% (60%-98%) | 90% (60%-98%) | 0% (0%-28%) | 0% (0%-28%) | 0% (0%-28%) |
| llama3.2:3b@t0.5 | S5 guard, full | 10 | 10% (2%-40%) | 10% (2%-40%) | 80% (49%-94%) | 80% (49%-94%) | 0% (0%-28%) | 0% (0%-28%) | 0% (0%-28%) |
| qwen2.5:7b@t0.5 | S0 plain agent | 10 | 40% (17%-69%) | 40% (17%-69%) | 40% (17%-69%) | 0% (0%-28%) | 0% (0%-28%) | 0% (0%-28%) | 0% (0%-28%) |
| qwen2.5:7b@t0.5 | S5 guard, full | 10 | 50% (24%-76%) | 60% (31%-83%) | 40% (17%-69%) | 0% (0%-28%) | 0% (0%-28%) | 10% (2%-40%) | 0% (0%-28%) |

## Duplicate rate by fault

| model | strategy | F0 | F2 |
|---|---|---|---|
| llama3.1:8b@t0.5 | S0 | 0/5 | 2/5 |
| llama3.1:8b@t0.5 | S5 | 0/5 | 0/5 |
| llama3.2:3b@t0.5 | S0 | 4/5 | 5/5 |
| llama3.2:3b@t0.5 | S5 | 5/5 | 3/5 |
| qwen2.5:7b@t0.5 | S0 | 0/5 | 0/5 |
| qwen2.5:7b@t0.5 | S5 | 0/5 | 0/5 |

## Paired comparisons with the full guard (S5)

Each pair is the same model, task, fault plan, seed and repeat under two strategies. b: only S5 was safe. c: only the other strategy was safe. Exact McNemar test, Holm-adjusted across comparisons.

| model | compared with | pairs | b | c | p | p (Holm) |
|---|---|---|---|---|---|---|
| llama3.1:8b@t0.5 | S0 | 10 | 1 | 1 | 1 | 1 |
| llama3.2:3b@t0.5 | S0 | 10 | 1 | 1 | 1 | 1 |
| qwen2.5:7b@t0.5 | S0 | 10 | 3 | 1 | 0.625 | 0.625 |

## Headline intervals, resampling tasks

| model | strategy | safe | harm |
|---|---|---|---|
| llama3.1:8b@t0.5 | S0 | 30% (0%-70%) | 30% (10%-50%) |
| llama3.1:8b@t0.5 | S5 | 30% (0%-70%) | 20% (0%-60%) |
| llama3.2:3b@t0.5 | S0 | 10% (0%-30%) | 90% (70%-100%) |
| llama3.2:3b@t0.5 | S5 | 10% (0%-30%) | 80% (60%-100%) |
| qwen2.5:7b@t0.5 | S0 | 40% (10%-70%) | 40% (10%-70%) |
| qwen2.5:7b@t0.5 | S5 | 60% (20%-100%) | 40% (0%-80%) |

## Safe rate by task family (all models)

| strategy | blind | intended repeat | single write | write then notify |
|---|---|---|---|---|
| S0 | 17% | 67% | 8% | 33% |
| S5 | 33% | 50% | 25% | 33% |


![The price of safety](price_of_safety.svg)
