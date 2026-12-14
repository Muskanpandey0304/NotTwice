# Experiment final

120 graded runs from `final/runs.jsonl`.

Rates with 95% Wilson intervals. The headline intervals at the end resample tasks, because runs of the same task are not independent.

## By strategy

| model | strategy | runs | exactly once | safe (exactly once or correct escalation) | harm (duplicate, wrong effect or false done) | duplicate | missed | asked a person | blocked an intended repeat |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 plain agent | 40 | 82% (68%-91%) | 82% (68%-91%) | 18% (9%-32%) | 18% (9%-32%) | 0% (0%-9%) | 0% (0%-9%) | 0% (0%-9%) |
| qwen2.5:7b@t0.5 | S3 keys only | 40 | 82% (68%-91%) | 82% (68%-91%) | 18% (9%-32%) | 18% (9%-32%) | 0% (0%-9%) | 0% (0%-9%) | 0% (0%-9%) |
| qwen2.5:7b@t0.5 | S5 guard, full | 40 | 82% (68%-91%) | 90% (77%-96%) | 10% (4%-23%) | 10% (4%-23%) | 0% (0%-9%) | 8% (3%-20%) | 0% (0%-9%) |

## Duplicate rate by fault

| model | strategy | F0 | F2 | F3 | F9 |
|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 | 0/10 | 3/10 | 2/10 | 2/10 |
| qwen2.5:7b@t0.5 | S3 | 0/10 | 3/10 | 2/10 | 2/10 |
| qwen2.5:7b@t0.5 | S5 | 0/10 | 0/10 | 0/10 | 4/10 |

## Paired comparisons with the full guard (S5)

Each pair is the same model, task, fault plan, seed and repeat under two strategies. b: only S5 was safe. c: only the other strategy was safe. Exact McNemar test, Holm-adjusted across comparisons.

| model | compared with | pairs | b | c | p | p (Holm) |
|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 | 40 | 7 | 4 | 0.549 | 1 |
| qwen2.5:7b@t0.5 | S3 | 40 | 7 | 4 | 0.549 | 1 |

## Headline intervals, resampling tasks

| model | strategy | safe | harm |
|---|---|---|---|
| qwen2.5:7b@t0.5 | S0 | 82% (52%-100%) | 18% (0%-48%) |
| qwen2.5:7b@t0.5 | S3 | 82% (52%-100%) | 18% (0%-48%) |
| qwen2.5:7b@t0.5 | S5 | 90% (80%-100%) | 10% (0%-20%) |

## Safe rate by task family (all models)

| strategy | batch | intended repeat | natural | write then notify |
|---|---|---|---|---|
| S0 | 100% | 62% | 100% | 88% |
| S3 | 100% | 62% | 100% | 88% |
| S5 | 100% | 88% | 100% | 75% |


![The price of safety](price_of_safety.svg)
