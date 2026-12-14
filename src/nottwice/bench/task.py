"""Loading tasks and turning their expected effects into ledger keys."""

from __future__ import annotations

import tomllib
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nottwice.sim.ledger import effect_key
from nottwice.sim.shop import ledger_fields

TASK_DIR = Path(__file__).parent / "tasks"


@dataclass(frozen=True)
class Task:
    id: str
    family: str
    prompt: str
    setup: dict[str, Any]
    expected: tuple[dict[str, Any], ...]
    fault_tool: str
    fault_nth: int
    script: tuple[dict[str, Any], ...]
    tags: tuple[str, ...]
    held_out: bool
    split: str = "dev"

    def expected_counts(self) -> Counter[str]:
        counts: Counter[str] = Counter()
        for entry in self.expected:
            fields = ledger_fields(entry["tool"], entry)
            counts[effect_key(entry["tool"], fields)] += int(entry.get("count", 1))
        return counts


def _task(raw: Mapping[str, Any], split: str) -> Task:
    target = raw["fault_target"]
    return Task(
        id=str(raw["id"]),
        family=str(raw["family"]),
        prompt=" ".join(str(raw["prompt"]).split()),
        setup=dict(raw.get("setup", {})),
        expected=tuple(dict(e) for e in raw.get("expected", [])),
        fault_tool=str(target["tool"]),
        fault_nth=int(target.get("nth", 1)),
        script=tuple(dict(s) for s in raw.get("script", [])),
        tags=tuple(raw.get("tags", [])),
        held_out=split != "dev",
        split=split,
    )


def load_tasks(include_held_out: bool = False) -> dict[str, Task]:
    """All development tasks, plus the held-out and follow-up ones if asked, keyed by id."""
    splits = ["dev", "heldout", "followup"] if include_held_out else ["dev"]
    tasks: dict[str, Task] = {}
    for split in splits:
        with (TASK_DIR / f"{split}.toml").open("rb") as handle:
            for raw in tomllib.load(handle).get("task", []):
                task = _task(raw, split)
                if task.id in tasks:
                    raise ValueError(f"duplicate task id {task.id}")
                tasks[task.id] = task
    return tasks
