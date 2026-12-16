"""Running one task once (a run), and running a grid of runs.

One run: build a fresh shop and network from the task and a seeded fault plan, let the
agent work through the strategy's harness, restart the agent once if the fault crashes it,
let any late effects land, then grade. Everything that happens goes to the run's event log.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import time
import zlib
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from nottwice.agent import prompts
from nottwice.agent.llm.base import ChatModel
from nottwice.agent.llm.cassette import Cassette, MissingRecording, RecordingModel
from nottwice.agent.llm.ollama import (
    ContextTooLong,
    ModelAborted,
    ModelTimeout,
    OllamaError,
    OllamaModel,
)
from nottwice.agent.llm.scripted import POLICIES, Policy, ScriptedModel
from nottwice.agent.loop import SessionResult, run_session
from nottwice.core import Journal
from nottwice.sim import catalog
from nottwice.sim.clock import SimClock
from nottwice.sim.faults import FAULTS, FaultPlan, make_plan
from nottwice.sim.ledger import Effect, Ledger
from nottwice.sim.network import CrashSignal, Network
from nottwice.sim.shop import Shop

from .grader import grade, undecidable
from .strategies import LAB_CONTRACTS, SETTLE_SECONDS, STRATEGIES, Harness
from .task import Task

RESTART_SECONDS = 30.0
SETTLE_HORIZON_SECONDS = 24 * 3600.0
MAX_SESSIONS = 2
Mode = Literal["live", "replay"]


@dataclass(frozen=True)
class ModelSpec:
    """backend "scripted": name is the policy (retry, give_up). backend "ollama": a model tag."""

    backend: Literal["scripted", "ollama"]
    name: str
    temperature: float = 0.0
    num_ctx: int = 8192
    base_url: str = "http://localhost:11434"

    @property
    def label(self) -> str:
        if self.backend == "scripted":
            return f"scripted:{self.name}"
        return f"{self.name}@t{self.temperature:g}"


@dataclass(frozen=True)
class RunSpec:
    task: str
    fault: str
    strategy: str
    model: ModelSpec
    seed: int
    repeat: int

    @property
    def run_id(self) -> str:
        raw = json.dumps(
            [self.task, self.fault, self.strategy, self.model.label, self.seed, self.repeat]
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    @property
    def world_seed(self) -> str:
        """Same for every strategy, so strategies are compared on identical fault plans."""
        return f"{self.seed}|{self.task}|{self.fault}|{self.repeat}"

    @property
    def model_seed(self) -> int:
        return zlib.crc32(f"{self.seed}|{self.task}|{self.fault}|{self.repeat}".encode())


@dataclass
class RunOutput:
    row: dict[str, Any]
    events: list[dict[str, Any]] = field(default_factory=list)


def fault_plan(spec: RunSpec, task: Task) -> FaultPlan | None:
    if spec.fault == "F0":
        return None
    plan = make_plan(spec.fault, task.fault_tool, task.fault_nth, random.Random(spec.world_seed))
    if plan is None:
        raise ValueError(f"fault {spec.fault} does not apply to task {task.id}")
    return plan


def applies(fault: str, task: Task) -> bool:
    return fault == "F0" or FAULTS[fault].applies_to(task.fault_tool)


def execute_run(
    spec: RunSpec,
    task: Task,
    model_for_session: Callable[[int], ChatModel],
    *,
    journal_path: Path | None = None,
    max_model_calls: int = 20,
    scope: str | None = None,
) -> RunOutput:
    started = time.perf_counter()
    clock = SimClock()
    events: list[dict[str, Any]] = []

    def log(kind: str, data: dict[str, Any]) -> None:
        events.append({"t": round(clock.now(), 3), "kind": kind, **data})

    def on_effect(effect: Effect) -> None:
        log(
            "shop.effect",
            {"tool": effect.tool, "fields": dict(effect.fields), "request_id": effect.request_id},
        )

    plan = fault_plan(spec, task)
    strategy = STRATEGIES[spec.strategy]
    ledger = Ledger(on_record=on_effect)
    shop = Shop(task.setup, clock, ledger, read_lag=plan.read_lag if plan else 0.0)
    network = Network(shop, clock, plan, log)
    tools = catalog.model_tools(with_request_id=strategy.request_id_param)
    system = prompts.system_prompt(*strategy.prompt_extras)
    log(
        "run.start",
        {"run_id": spec.run_id, "spec": _spec_dict(spec), "plan": asdict(plan) if plan else None},
    )

    journal = Journal(journal_path) if journal_path else Journal()
    result: SessionResult | None = None
    claim: str | None = None
    sessions = 0
    try:
        for index in range(MAX_SESSIONS):
            sessions = index + 1
            session = f"s{index}"
            log("session.start", {"session": session})
            if journal_path and index > 0:
                journal.close()
                journal = Journal(journal_path)  # a restarted process reopens its journal
            harness = Harness(
                strategy,
                network,
                clock,
                journal=journal,
                scope=scope or spec.run_id,
                session=session,
                log=log,
            )
            if harness.guard is not None and index > 0:
                harness.guard.recover()

            def execute(
                tool: str, args: dict[str, Any], turn: int, h: Harness = harness
            ) -> dict[str, Any]:
                output = h.execute(tool, args, turn)
                if network.crash_pending:
                    network.crash_pending = False
                    log("crash", {"point": "after_reply"})
                    raise CrashSignal("after_reply")
                return output

            try:
                result = run_session(
                    model=model_for_session(index),
                    system_prompt=system,
                    task_prompt=task.prompt,
                    tools=tools,
                    execute=execute,
                    log=log,
                    advance=clock.sleep,
                    max_model_calls=max_model_calls,
                )
                claim = result.claim
                if strategy.checks_report and harness.guard is not None and claim is not None:
                    claim = harness.guard.check_report(claim).status
                break
            except CrashSignal as crash:
                log("session.crashed", {"session": session, "point": crash.point})
                clock.sleep(RESTART_SECONDS)
    finally:
        journal.close()

    clock.advance_to(clock.now() + SETTLE_HORIZON_SECONDS)  # let late effects land
    contract = LAB_CONTRACTS.get(task.fault_tool)
    is_undecidable = undecidable(plan, contract.kind if contract else "none", SETTLE_SECONDS)
    merged = {
        e["tool"]
        for e in events
        if e["kind"] == "guard.decision" and e["decision"] in ("retry", "replay")
    }
    graded = grade(
        expected=task.expected_counts(),
        actual=ledger.counts(),
        claim=claim,
        is_undecidable=is_undecidable,
        merged_tools=merged,
    )
    log("run.graded", {"outcome": graded.outcome, "flags": list(graded.flags), "claim": claim})
    row = {
        **_spec_dict(spec),
        "run_id": spec.run_id,
        "family": task.family,
        "held_out": task.held_out,
        "fault_kind": plan.kind if plan else "none",
        "fault_detail": _plan_detail(plan),
        "outcome": graded.outcome,
        "flags": list(graded.flags),
        "claim": claim,
        "undecidable": graded.undecidable,
        "sessions": sessions,
        "ended": result.ended if result else "crashed",
        "model_calls": result.model_calls if result else 0,
        "tool_calls": result.tool_calls if result else 0,
        "invalid_calls": result.invalid_calls if result else 0,
        "text_tool_calls": result.text_calls if result else 0,
        "truncated_replies": result.truncated if result else 0,
        "prompt_tokens": result.prompt_tokens if result else 0,
        "output_tokens": result.output_tokens if result else 0,
        "sim_seconds": round(
            max((e["t"] for e in events if e["kind"] != "run.graded"), default=0.0), 1
        ),
        "wall_seconds": round(time.perf_counter() - started, 3),
        "actual": dict(ledger.counts()),
        "expected": dict(task.expected_counts()),
        "error": None,
    }
    return RunOutput(row, events)


def _spec_dict(spec: RunSpec) -> dict[str, Any]:
    return {
        "task": spec.task,
        "fault": spec.fault,
        "strategy": spec.strategy,
        "model": spec.model.label,
        "model_spec": asdict(spec.model),
        "backend": spec.model.backend,
        "seed": spec.seed,
        "repeat": spec.repeat,
    }


def _plan_detail(plan: FaultPlan | None) -> str:
    if plan is None:
        return ""
    if plan.kind in ("late_commit", "late_redelivery"):
        return f"delay={plan.delay:.1f}s"
    if plan.kind == "crash":
        return plan.crash_point
    if plan.kind == "stale_lookup":
        return f"lag={plan.read_lag:.0f}s"
    return ""


# ---- grids ---------------------------------------------------------------------------------


def scripted_model_factory(spec: RunSpec, task: Task) -> Callable[[int], ChatModel]:
    if spec.model.name not in POLICIES:
        raise ValueError(f"unknown scripted policy {spec.model.name}")
    policy: Policy = "retry" if spec.model.name == "retry" else "give_up"
    return lambda _session: ScriptedModel(task.script, policy)


def run_scripted(specs: Iterable[RunSpec], tasks: dict[str, Task]) -> list[dict[str, Any]]:
    """Run scripted specs in memory: no files, no model. Used by CI and the golden test."""
    rows = []
    for spec in specs:
        task = tasks[spec.task]
        rows.append(execute_run(spec, task, scripted_model_factory(spec, task)).row)
    return rows


def write_events(path: Path, events: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, sort_keys=True, default=str) + "\n")


def read_events(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class GridStopped(Exception):
    pass


def run_grid(
    specs: list[RunSpec],
    tasks: dict[str, Task],
    out_dir: Path,
    *,
    mode: Mode = "live",
    cassettes_from: Path | None = None,
    recording_of: Callable[[RunSpec], str] | None = None,
    max_model_calls: int = 20,
    time_budget_seconds: float | None = None,
    progress: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    """Run every spec not already in out_dir/runs.jsonl. Resumable: stop and start again.

    mode "live" calls the model and records its answers; mode "replay" reads the recorded
    answers from cassettes_from (default out_dir) and calls no model. recording_of names
    the run whose recording a spec replays; by default its own.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    results = out_dir / "runs.jsonl"
    done = {row["run_id"] for row in read_rows(results)}
    todo = [spec for spec in specs if spec.run_id not in done]
    already = len(specs) - len(todo)
    progress(f"{len(specs)} runs in the grid, {already} already done, {len(todo)} to run")
    started = time.perf_counter()
    new_rows = []
    model_info: dict[str, dict[str, Any]] = {}
    for number, spec in enumerate(todo, start=1):
        if time_budget_seconds is not None and time.perf_counter() - started > time_budget_seconds:
            progress("time budget used up; stopping. Run the same command again to continue.")
            break
        task = tasks[spec.task]
        run_dir = out_dir / "runs" / spec.run_id
        recorded = recording_of(spec) if recording_of else spec.run_id
        source = (cassettes_from or out_dir) / "runs" / recorded / "cassette.jsonl.gz"
        cassette = Cassette(source if mode == "replay" else run_dir / "cassette.jsonl.gz")
        if mode == "live":
            cassette.entries = []  # never extend a recording left by an unfinished attempt
        if mode == "live" and spec.model.backend == "ollama" and spec.model.label not in model_info:
            try:
                model_info[spec.model.label] = OllamaModel(
                    spec.model.name, base_url=spec.model.base_url
                ).describe()
            except OllamaError as error:
                raise GridStopped(str(error)) from error
        factory = _model_factory(spec, task, cassette, mode)
        try:
            output = execute_run(
                spec,
                task,
                factory,
                journal_path=_journal_path(run_dir),
                max_model_calls=max_model_calls,
                # A replay keeps the recorded run's IDs: a service may echo them to the model.
                scope=recorded,
            )
        except OllamaError as error:
            raise GridStopped(str(error)) from error
        except (ContextTooLong, ModelTimeout, ModelAborted, MissingRecording) as error:
            row = {**_spec_dict(spec), "run_id": spec.run_id, "outcome": "error", "flags": []}
            output = RunOutput({**row, "error": f"{type(error).__name__}: {error}"})
        output.row["model_info"] = model_info.get(spec.model.label, {})
        if mode == "live" and spec.model.backend != "scripted":
            cassette.save()
        write_events(run_dir / "events.jsonl.gz", output.events)
        with results.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(output.row, sort_keys=True, default=str) + "\n")
        new_rows.append(output.row)
        elapsed = time.perf_counter() - started
        eta = elapsed / number * (len(todo) - number)
        progress(
            f"[{number}/{len(todo)}] {spec.model.label} {spec.strategy} {spec.task} {spec.fault}"
            f" -> {output.row['outcome']}  (about {eta / 60:.0f} min left)"
        )
    return new_rows


def _journal_path(run_dir: Path) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "journal.db"
    for suffix in ("", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    return path


def _model_factory(
    spec: RunSpec, task: Task, cassette: Cassette, mode: Mode
) -> Callable[[int], ChatModel]:
    if spec.model.backend == "scripted":
        return scripted_model_factory(spec, task)
    if mode == "replay":
        replay = RecordingModel(cassette, "replay", name=spec.model.name)
        return lambda _session: replay
    model = OllamaModel(
        spec.model.name,
        base_url=spec.model.base_url,
        temperature=spec.model.temperature,
        seed=spec.model_seed,
        num_ctx=spec.model.num_ctx,
    )
    recorder = RecordingModel(cassette, "record", inner=model)
    return lambda _session: recorder
