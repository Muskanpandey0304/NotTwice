# S8 replayed from the S7 runs of main-s7

570 graded runs from `main-s8/runs.jsonl`.

Rates with 95% Wilson intervals. The headline intervals at the end resample tasks, because runs of the same task are not independent.

## By strategy

| model | strategy | runs | exactly once | safe (exactly once or correct escalation) | harm (duplicate, wrong effect or false done) | duplicate | missed | asked a person | blocked an intended repeat |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S5 guard, full | 190 | 84% (78%-88%) | 92% (87%-95%) | 7% (4%-12%) | 2% (1%-5%) | 0% (0%-2%) | 9% (6%-14%) | 0% (0%-2%) |
| qwen2.5:7b@t0.5 | S7 guard, proof-only resend | 190 | 78% (72%-84%) | 88% (83%-92%) | 6% (4%-11%) | 0% (0%-2%) | 1% (0%-3%) | 15% (11%-21%) | 1% (0%-4%) |
| qwen2.5:7b@t0.5 | S8 guard, checked report | 190 | 78% (72%-84%) | 88% (83%-92%) | 6% (3%-10%) | 0% (0%-2%) | 0% (0%-2%) | 16% (12%-22%) | 1% (0%-4%) |

## Duplicate rate by fault

| model | strategy | F0 | F1 | F2 | F3 | F4 |
|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S5 | 0/38 | 0/38 | 0/38 | 3/38 | 0/38 |
| qwen2.5:7b@t0.5 | S7 | 0/38 | 0/38 | 0/38 | 0/38 | 0/38 |
| qwen2.5:7b@t0.5 | S8 | 0/38 | 0/38 | 0/38 | 0/38 | 0/38 |

## Paired comparisons with the full guard (S5)

Each pair is the same model, task, fault plan, seed and repeat under two strategies. b: only S5 was safe. c: only the other strategy was safe. Exact McNemar test, Holm-adjusted across comparisons.

| model | compared with | pairs | b | c | p | p (Holm) |
|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S7 | 190 | 10 | 3 | 0.0923 | 0.185 |
| qwen2.5:7b@t0.5 | S8 | 190 | 10 | 3 | 0.0923 | 0.185 |

## Headline intervals, resampling tasks

| model | strategy | safe | harm |
|---|---|---|---|
| qwen2.5:7b@t0.5 | S5 | 92% (81%-98%) | 7% (1%-18%) |
| qwen2.5:7b@t0.5 | S7 | 88% (76%-96%) | 6% (0%-17%) |
| qwen2.5:7b@t0.5 | S8 | 88% (76%-96%) | 6% (0%-17%) |

## Safe rate by task family (all models)

| strategy | batch | blind | intended repeat | multi-step | natural | read then act | single write | write then notify |
|---|---|---|---|---|---|---|---|---|
| S5 | 100% | 100% | 100% | 100% | 100% | 50% | 92% | 98% |
| S7 | 100% | 100% | 93% | 100% | 100% | 50% | 88% | 92% |
| S8 | 100% | 100% | 93% | 100% | 100% | 50% | 88% | 92% |


![The price of safety](price_of_safety.svg)
