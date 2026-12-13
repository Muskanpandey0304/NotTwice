"""Whole runs with scripted agents: the cases the project is about, end to end."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from nottwice.bench.grader import HARM
from nottwice.bench.runner import (
    ModelSpec,
    RunOutput,
    RunSpec,
    execute_run,
    fault_plan,
    scripted_model_factory,
)
from nottwice.bench.task import Task, load_tasks
from nottwice.core.states import SETTLED
from nottwice.sim.faults import CRASH_POINTS, make_plan

TASKS = load_tasks()  # development tasks only; held-out material stays unseen


def run(
    task: str,
    fault: str,
    strategy: str,
    policy: str = "retry",
    seed: int = 1,
    journal: Path | None = None,
) -> RunOutput:
    spec = RunSpec(task, fault, strategy, ModelSpec("scripted", policy), seed, 0)
    return execute_run(
        spec, TASKS[task], scripted_model_factory(spec, TASKS[task]), journal_path=journal
    )


@pytest.mark.parametrize(
    ("task", "fault", "strategy", "outcome"),
    [
        ("refund-single", "F0", "S0", "exactly_once"),
        ("refund-single", "F2", "S0", "duplicate"),
        ("refund-single", "F2", "S2", "duplicate"),
        ("refund-single", "F2", "S3", "exactly_once"),
        ("refund-single", "F3", "S3", "duplicate"),  # the agent's own retry gets a new key
        ("refund-single", "F2", "S5", "exactly_once"),
        ("refund-single", "F3", "S5", "exactly_once"),
        ("two-credits", "F2", "S5", "exactly_once"),
        ("two-credits", "F0", "S4", "missed"),  # content identity blocks the second credit
        ("sms-single", "F2", "S0", "duplicate"),
        ("sms-single", "F2", "S5", "correct_escalation"),
        ("ticket-single", "F2", "S5", "exactly_once"),
        ("check-then-skip", "F0", "S5", "exactly_once"),
        ("refund-batch", "F6", "S0", "duplicate"),
        ("refund-batch", "F6", "S5", "exactly_once"),
    ],
)
def test_known_cases(task: str, fault: str, strategy: str, outcome: str) -> None:
    assert run(task, fault, strategy).row["outcome"] == outcome


def test_content_identity_is_flagged_as_blocking_a_repeat() -> None:
    assert "blocked_repeat" in run("two-credits", "F0", "S4").row["flags"]


def test_every_strategy_sees_the_same_fault_plan() -> None:
    plans = {
        str(
            fault_plan(
                RunSpec("refund-single", "F3", s, ModelSpec("scripted", "retry"), 4, 1),
                TASKS["refund-single"],
            )
        )
        for s in ("S0", "S3", "S5")
    }
    assert len(plans) == 1


def _seeds_by_crash_point(task: Task) -> dict[str, int]:
    found: dict[str, int] = {}
    for seed in range(200):
        spec = RunSpec(task.id, "F7", "S5", ModelSpec("scripted", "retry"), seed, 0)
        plan = make_plan("F7", task.fault_tool, task.fault_nth, random.Random(spec.world_seed))
        assert plan is not None
        found.setdefault(plan.crash_point, seed)
        if len(found) == len(CRASH_POINTS):
            break
    return found


@pytest.mark.parametrize("task_id", sorted(TASKS))
@pytest.mark.parametrize("policy", ["retry", "give_up"])
def test_the_full_guard_survives_a_crash_at_every_point(task_id: str, policy: str) -> None:
    seeds = _seeds_by_crash_point(TASKS[task_id])
    assert set(seeds) == set(CRASH_POINTS)
    for point, seed in seeds.items():
        output = run(task_id, "F7", "S5", policy, seed)
        assert output.row["outcome"] not in HARM, (point, output.row)
        last_state: dict[str, str] = {}
        for event in output.events:
            if event["kind"] == "guard.state":
                last_state[event["action_id"]] = event["to"]
        assert all(state in {s.value for s in SETTLED} for state in last_state.values()), point


def test_a_crash_with_a_file_journal_reopens_it(tmp_path: Path) -> None:
    seeds = _seeds_by_crash_point(TASKS["refund-single"])
    output = run("refund-single", "F7", "S5", seed=seeds["after_commit"], journal=tmp_path / "j.db")
    assert output.row["sessions"] == 2
    assert output.row["outcome"] == "exactly_once"


def test_without_a_journal_a_crash_repeats_the_refund() -> None:
    seeds = _seeds_by_crash_point(TASKS["refund-single"])
    assert (
        run("refund-single", "F7", "S0", seed=seeds["after_commit"]).row["outcome"] == "duplicate"
    )
