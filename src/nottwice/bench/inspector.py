"""The run inspector: one static HTML page, no server and no extra packages.

Pick a model, task and fault; the page shows the same run under two strategies side by
side, as lane timelines (model, agent, harness, guard, network, shop, ledger) with a hover
tooltip on every event and a plain event table under each timeline. Effects beyond what the
task asked for are marked. The page can be hosted anywhere, for example GitHub Pages.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from .runner import read_events, read_rows
from .strategies import STRATEGIES
from .task import Task, load_tasks
from .timeline import LANES, describe

LANE_ORDER = ["model", "agent", "harness", "guard", "network", "shop", "LEDGER"]


def compact_events(
    events: Sequence[Mapping[str, Any]], expected: Mapping[str, int]
) -> list[list[Any]]:
    """[time, lane, text, tag] per event. tag: fault, crash, effect, extra or finish."""
    seen: Counter[str] = Counter()
    out: list[list[Any]] = []
    for event in events:
        kind = str(event["kind"])
        text = describe(event)
        lane = LANES.get(kind, "")
        if text is None or kind in ("run.graded", "session.start") or lane not in LANE_ORDER:
            if kind in ("crash", "session.crashed"):
                out.append([event["t"], "agent", text or "crash", "crash"])
            continue
        tag = ""
        if kind == "net.request" and event.get("fault") not in (None, "none"):
            tag = "fault"
        elif kind == "shop.effect":
            key = json.dumps({"tool": event["tool"], **event["fields"]}, sort_keys=True)
            seen[key] += 1
            tag = "extra" if seen[key] > expected.get(key, 0) else "effect"
        elif kind == "agent.finish":
            tag = "finish"
        out.append([event["t"], lane, text, tag])
    return out


def run_entry(row: Mapping[str, Any], events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    expected = {str(k): int(v) for k, v in row.get("expected", {}).items()}
    return {
        "model": row["model"],
        "task": row["task"],
        "fault": row["fault"],
        "detail": row.get("fault_detail", ""),
        "strategy": row["strategy"],
        "outcome": row["outcome"],
        "flags": row.get("flags", []),
        "claim": row.get("claim"),
        "events": compact_events(events, expected),
    }


def build_page(entries: Iterable[dict[str, Any]], tasks: Mapping[str, Task], title: str) -> str:
    entries = list(entries)
    data = {
        "title": title,
        "runs": entries,
        "prompts": {t.id: t.prompt for t in tasks.values()},
        "strategies": {s.id: s.name for s in STRATEGIES.values()},
        "lanes": LANE_ORDER,
    }
    payload = json.dumps(data, separators=(",", ":"), default=str).replace("</", "<\\/")
    return _TEMPLATE.replace("__TITLE__", title).replace("__DATA__", payload)


def build_from_results(
    results_dir: Path, out: Path, strategies: Sequence[str], max_runs: int = 600
) -> int:
    rows = [
        r
        for r in read_rows(results_dir / "runs.jsonl")
        if r.get("strategy") in strategies and r.get("outcome") != "error"
    ]
    entries = []
    for row in rows[:max_runs]:
        path = results_dir / "runs" / row["run_id"] / "events.jsonl.gz"
        if path.exists():
            entries.append(run_entry(row, read_events(path)))
    out.parent.mkdir(parents=True, exist_ok=True)
    page = build_page(entries, load_tasks(include_held_out=True), f"Runs from {results_dir.name}")
    out.write_text(page, encoding="utf-8")
    return len(entries)


def build_scripted(out: Path, strategies: Sequence[str]) -> int:
    """An inspector for the scripted grid (retry agent), built in memory: no model needed."""
    from .experiments import scripted_grid
    from .runner import execute_run, scripted_model_factory

    experiment = scripted_grid()
    tasks = experiment.load_tasks()
    entries = []
    for spec in experiment.specs(tasks):
        if spec.strategy in strategies and spec.model.name == "retry":
            task = tasks[spec.task]
            output = execute_run(spec, task, scripted_model_factory(spec, task))
            entries.append(run_entry(output.row, output.events))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_page(entries, tasks, "Scripted agent, every task and fault"), "utf-8")
    return len(entries)


_TEMPLATE = (Path(__file__).parent / "inspector.html").read_text(encoding="utf-8")
