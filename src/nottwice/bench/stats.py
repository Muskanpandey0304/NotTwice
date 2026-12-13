"""Statistics with the standard library only.

- wilson:            95% interval for a rate.
- mcnemar_exact:     paired test for two strategies run on identical cases.
- holm:              correction when several comparisons are made at once.
- bootstrap_by_task: interval for a rate when runs of the same task are not independent;
                     it resamples tasks, not runs.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

Row = Mapping[str, Any]


def wilson(successes: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return (max(0.0, centre - half), min(1.0, centre + half))


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar test. b: pairs where only the first strategy succeeded;
    c: pairs where only the second did."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2.0**n
    return min(1.0, 2 * tail)


def holm(p_values: Mapping[str, float]) -> dict[str, float]:
    """Holm-adjusted p-values (controls the chance of any false positive)."""
    ordered = sorted(p_values.items(), key=lambda item: item[1])
    m = len(ordered)
    adjusted: dict[str, float] = {}
    running = 0.0
    for rank, (name, p) in enumerate(ordered):
        running = max(running, min(1.0, (m - rank) * p))
        adjusted[name] = running
    return adjusted


def bootstrap_by_task(
    rows: Sequence[Row],
    value: Callable[[Row], float],
    *,
    resamples: int = 2000,
    seed: int = 0,
    level: float = 0.95,
) -> tuple[float, float]:
    by_task: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        by_task[str(row["task"])].append(value(row))
    groups = list(by_task.values())
    if not groups:
        return (0.0, 1.0)
    rng = random.Random(seed)
    means = []
    for _ in range(resamples):
        picked = [groups[rng.randrange(len(groups))] for _ in groups]
        total = sum(sum(g) for g in picked)
        count = sum(len(g) for g in picked)
        means.append(total / count)
    means.sort()
    low_index = int((1 - level) / 2 * resamples)
    high_index = min(resamples - 1, int((1 + level) / 2 * resamples))
    return (means[low_index], means[high_index])


def paired(
    rows: Sequence[Row], first: str, second: str, success: Callable[[Row], bool]
) -> tuple[int, int, int]:
    """Pair runs of two strategies on the same (model, task, fault, seed, repeat).
    Returns (pairs, b, c) for McNemar."""
    keyed: dict[tuple[Any, ...], dict[str, bool]] = defaultdict(dict)
    for row in rows:
        if row["strategy"] in (first, second):
            key = (row["model"], row["task"], row["fault"], row["seed"], row["repeat"])
            keyed[key][str(row["strategy"])] = success(row)
    b = c = pairs = 0
    for outcomes in keyed.values():
        if first in outcomes and second in outcomes:
            pairs += 1
            b += outcomes[first] and not outcomes[second]
            c += outcomes[second] and not outcomes[first]
    return pairs, b, c
