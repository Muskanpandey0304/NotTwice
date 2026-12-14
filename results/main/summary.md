# Experiment main

949 graded runs from `main/runs.jsonl`; 1 runs ended in an error and are left out.

Rates with 95% Wilson intervals. The headline intervals at the end resample tasks, because runs of the same task are not independent.

## By strategy

| model | strategy | runs | exactly once | safe (exactly once or correct escalation) | harm (duplicate, wrong effect or false done) | duplicate | missed | asked a person | blocked an intended repeat |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 plain agent | 190 | 41% (34%-48%) | 44% (37%-51%) | 26% (21%-33%) | 9% (6%-14%) | 11% (7%-16%) | 11% (7%-16%) | 0% (0%-2%) |
| qwen2.5:7b@t0.5 | S1 prompt only | 190 | 37% (30%-44%) | 43% (36%-50%) | 29% (23%-36%) | 14% (10%-20%) | 7% (4%-11%) | 39% (32%-46%) | 0% (0%-2%) |
| qwen2.5:7b@t0.5 | S2 blind retries | 190 | 41% (34%-48%) | 41% (34%-48%) | 59% (52%-66%) | 41% (34%-48%) | 0% (0%-2%) | 0% (0%-2%) | 0% (0%-2%) |
| qwen2.5:7b@t0.5 | S3 keys only | 189 | 54% (47%-61%) | 57% (49%-63%) | 23% (18%-30%) | 6% (3%-10%) | 5% (3%-9%) | 10% (6%-15%) | 0% (0%-2%) |
| qwen2.5:7b@t0.5 | S5 guard, full | 190 | 84% (78%-88%) | 92% (87%-95%) | 7% (4%-12%) | 2% (1%-5%) | 0% (0%-2%) | 9% (6%-14%) | 0% (0%-2%) |

## Duplicate rate by fault

| model | strategy | F0 | F1 | F2 | F3 | F4 |
|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 | 0/38 | 3/38 | 7/38 | 3/38 | 5/38 |
| qwen2.5:7b@t0.5 | S1 | 0/38 | 1/38 | 9/38 | 9/38 | 8/38 |
| qwen2.5:7b@t0.5 | S2 | 0/38 | 0/38 | 26/38 | 24/38 | 27/38 |
| qwen2.5:7b@t0.5 | S3 | 0/38 | 1/38 | 4/38 | 3/37 | 3/38 |
| qwen2.5:7b@t0.5 | S5 | 0/38 | 0/38 | 0/38 | 3/38 | 0/38 |

## Paired comparisons with the full guard (S5)

Each pair is the same model, task, fault plan, seed and repeat under two strategies. b: only S5 was safe. c: only the other strategy was safe. Exact McNemar test, Holm-adjusted across comparisons.

| model | compared with | pairs | b | c | p | p (Holm) |
|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 | 190 | 94 | 2 | 1.18e-25 | 3.53e-25 |
| qwen2.5:7b@t0.5 | S1 | 190 | 97 | 3 | 2.63e-25 | 5.26e-25 |
| qwen2.5:7b@t0.5 | S2 | 190 | 98 | 0 | 6.31e-30 | 2.52e-29 |
| qwen2.5:7b@t0.5 | S3 | 189 | 70 | 2 | 1.11e-18 | 1.11e-18 |

## Headline intervals, resampling tasks

| model | strategy | safe | harm |
|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 | 44% (29%-58%) | 26% (16%-38%) |
| qwen2.5:7b@t0.5 | S1 | 43% (30%-55%) | 29% (18%-42%) |
| qwen2.5:7b@t0.5 | S2 | 41% (28%-54%) | 59% (46%-72%) |
| qwen2.5:7b@t0.5 | S3 | 57% (39%-73%) | 23% (11%-39%) |
| qwen2.5:7b@t0.5 | S5 | 92% (81%-98%) | 7% (1%-18%) |

## Safe rate by task family (all models)

| strategy | batch | blind | intended repeat | multi-step | natural | read then act | single write | write then notify |
|---|---|---|---|---|---|---|---|---|
| S0 | 20% | 20% | 80% | 20% | 90% | 5% | 26% | 60% |
| S1 | 20% | 80% | 77% | 20% | 20% | 25% | 34% | 44% |
| S2 | 40% | 40% | 40% | 40% | 100% | 0% | 34% | 52% |
| S3 | 80% | 20% | 93% | 80% | 90% | 0% | 41% | 64% |
| S5 | 100% | 100% | 100% | 100% | 100% | 50% | 92% | 98% |


![The price of safety](price_of_safety.svg)
