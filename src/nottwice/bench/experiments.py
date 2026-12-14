"""Experiment configs (TOML) and how they expand into a list of runs."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nottwice.agent.llm.scripted import POLICIES
from nottwice.sim.faults import FAULTS

from .runner import ModelSpec, RunSpec, applies
from .strategies import STRATEGIES
from .task import Task, load_tasks


@dataclass(frozen=True)
class Experiment:
    name: str
    strategies: tuple[str, ...]
    faults: tuple[str, ...]
    tasks: tuple[str, ...]
    models: tuple[ModelSpec, ...]
    repeats: int = 1
    seed: int = 1
    max_model_calls: int = 20
    time_budget_hours: float | None = None
    include_held_out: bool = False

    def load_tasks(self) -> dict[str, Task]:
        return load_tasks(include_held_out=self.include_held_out)

    def specs(self, tasks: Mapping[str, Task] | None = None) -> list[RunSpec]:
        """Every run, grouped by model so each model is loaded once. Faults that do not
        apply to a task's target tool are skipped."""
        tasks = tasks if tasks is not None else self.load_tasks()
        specs = []
        for model in self.models:
            for repeat in range(self.repeats):
                for task_id in self.tasks:
                    for fault in self.faults:
                        if not applies(fault, tasks[task_id]):
                            continue
                        for strategy in self.strategies:
                            specs.append(
                                RunSpec(task_id, fault, strategy, model, self.seed, repeat)
                            )
        return specs


def _select_tasks(selector: Any, held_out: bool) -> tuple[str, ...]:
    tasks = load_tasks(include_held_out=True)
    if selector == "dev":
        return tuple(t.id for t in tasks.values() if not t.held_out)
    if selector in ("heldout", "followup"):
        return tuple(t.id for t in tasks.values() if t.split == selector)
    if selector == "all":
        return tuple(t.id for t in tasks.values() if held_out or not t.held_out)
    if isinstance(selector, dict) and "tags" in selector:
        wanted = set(selector["tags"])
        return tuple(
            t.id for t in tasks.values() if wanted & set(t.tags) and (held_out or not t.held_out)
        )
    ids = tuple(str(x) for x in selector)
    unknown = [i for i in ids if i not in tasks]
    if unknown:
        raise ValueError(f"unknown tasks: {', '.join(unknown)}")
    return ids


def _check(values: tuple[str, ...], known: Mapping[str, Any], what: str) -> tuple[str, ...]:
    unknown = [v for v in values if v not in known]
    if unknown:
        raise ValueError(f"unknown {what}: {', '.join(unknown)}")
    return values


def load_experiment(path: Path) -> Experiment:
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    held_out = bool(raw.get("include_held_out", False))
    models = []
    for entry in raw.get("models", []):
        backend = entry.get("backend", "ollama")
        if backend not in ("ollama", "scripted"):
            raise ValueError(f"unknown backend {backend}; only local models are supported")
        if backend == "scripted" and entry["name"] not in POLICIES:
            raise ValueError(f"scripted models are policies: {', '.join(POLICIES)}")
        models.append(
            ModelSpec(
                backend=backend,
                name=str(entry["name"]),
                temperature=float(entry.get("temperature", 0.0)),
                num_ctx=int(entry.get("num_ctx", 8192)),
                base_url=str(entry.get("base_url", "http://localhost:11434")),
            )
        )
    if not models:
        raise ValueError("an experiment needs at least one model")
    budget = raw.get("time_budget_hours")
    return Experiment(
        name=str(raw.get("name", path.stem)),
        strategies=_check(tuple(raw["strategies"]), STRATEGIES, "strategies"),
        faults=_check(tuple(raw["faults"]), FAULTS, "faults"),
        tasks=_select_tasks(raw.get("tasks", "dev"), held_out),
        models=tuple(models),
        repeats=int(raw.get("repeats", 1)),
        seed=int(raw.get("seed", 1)),
        max_model_calls=int(raw.get("max_model_calls", 20)),
        time_budget_hours=float(budget) if budget is not None else None,
        include_held_out=held_out,
    )


def scripted_grid(include_held_out: bool = False) -> Experiment:
    """Every strategy, fault and task with both scripted policies: the development grid."""
    tasks = load_tasks(include_held_out=include_held_out)
    return Experiment(
        name="scripted",
        strategies=tuple(STRATEGIES),
        faults=tuple(f for f in FAULTS if include_held_out or not FAULTS[f].held_out),
        tasks=tuple(tasks),
        models=tuple(ModelSpec("scripted", policy) for policy in POLICIES),
        include_held_out=include_held_out,
    )
