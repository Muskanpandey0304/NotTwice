# Experiment identity

288 graded runs from `identity/runs.jsonl`.

Rates with 95% Wilson intervals. The headline intervals at the end resample tasks, because runs of the same task are not independent.

## By strategy

| model | strategy | runs | exactly once | safe (exactly once or correct escalation) | harm (duplicate, wrong effect or false done) | duplicate | missed | asked a person | blocked an intended repeat |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S3 keys only | 72 | 61% (50%-72%) | 62% (51%-73%) | 18% (11%-28%) | 1% (0%-7%) | 0% (0%-5%) | 12% (7%-22%) | 0% (0%-5%) |
| qwen2.5:7b@t0.5 | S4 guard, content identity | 72 | 58% (47%-69%) | 58% (47%-69%) | 26% (18%-38%) | 1% (0%-7%) | 25% (16%-36%) | 3% (1%-10%) | 38% (27%-49%) |
| qwen2.5:7b@t0.5 | S5 guard, full | 72 | 96% (88%-99%) | 96% (88%-99%) | 3% (1%-10%) | 1% (0%-7%) | 0% (0%-5%) | 3% (1%-10%) | 0% (0%-5%) |
| qwen2.5:7b@t0.5 | S6 guard, model-made keys | 72 | 92% (83%-96%) | 92% (83%-96%) | 1% (0%-7%) | 1% (0%-7%) | 0% (0%-5%) | 3% (1%-10%) | 0% (0%-5%) |

## Duplicate rate by fault

| model | strategy | F0 | F2 | F3 |
|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S3 | 0/24 | 1/24 | 0/24 |
| qwen2.5:7b@t0.5 | S4 | 0/24 | 0/24 | 1/24 |
| qwen2.5:7b@t0.5 | S5 | 0/24 | 0/24 | 1/24 |
| qwen2.5:7b@t0.5 | S6 | 0/24 | 0/24 | 1/24 |

## Paired comparisons with the full guard (S5)

Each pair is the same model, task, fault plan, seed and repeat under two strategies. b: only S5 was safe. c: only the other strategy was safe. Exact McNemar test, Holm-adjusted across comparisons.

| model | compared with | pairs | b | c | p | p (Holm) |
|---|---|---|---|---|---|---|
| qwen2.5:7b@t0.5 | S3 | 72 | 25 | 1 | 8.05e-07 | 1.61e-06 |
| qwen2.5:7b@t0.5 | S4 | 72 | 27 | 0 | 1.49e-08 | 4.47e-08 |
| qwen2.5:7b@t0.5 | S6 | 72 | 3 | 0 | 0.25 | 0.25 |

## Headline intervals, resampling tasks

| model | strategy | safe | harm |
|---|---|---|---|
| qwen2.5:7b@t0.5 | S3 | 62% (35%-89%) | 18% (0%-43%) |
| qwen2.5:7b@t0.5 | S4 | 58% (24%-85%) | 26% (3%-58%) |
| qwen2.5:7b@t0.5 | S5 | 96% (92%-99%) | 3% (0%-6%) |
| qwen2.5:7b@t0.5 | S6 | 92% (83%-99%) | 1% (0%-4%) |

## Safe rate by task family (all models)

| strategy | intended repeat | single write |
|---|---|---|
| S3 | 96% | 42% |
| S4 | 0% | 93% |
| S5 | 100% | 93% |
| S6 | 100% | 87% |


![The price of safety](price_of_safety.svg)
