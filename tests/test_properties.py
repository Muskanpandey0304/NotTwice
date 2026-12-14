"""Property-based tests: random tasks, faults, seeds and agents under the full guard.

Invariants:
1. No wrong effects, ever.
2. A duplicate happens only where the architecture says no client-side guard can stop it:
   double delivery to a tool without keys, or a lookup slower than its declared settle time.
3. Every action the guard handled ends settled: done, failed or escalated.
4. A Blind tool is sent once per occurrence, never resent.
5. With proof-only resending (S7), a Lookup tool is never resent either, so only double
   delivery can duplicate it.
6. With a checked report (S8, S9), a run never ends as done or not_done while an action is
   unresolved.
7. With expiry and reference (S9), only double delivery or a lookup that lags longer than the
   settle time can duplicate a Lookup tool.
8. When lookups also say how recent they are (S10), only double delivery can.
"""

from __future__ import annotations

from collections import Counter

from hypothesis import given, settings
from hypothesis import strategies as st

from nottwice.bench.runner import ModelSpec, RunSpec, applies, execute_run, scripted_model_factory
from nottwice.bench.strategies import LAB_CONTRACTS
from nottwice.bench.task import load_tasks
from nottwice.core.states import SETTLED
from nottwice.sim.faults import FAULTS

TASKS = load_tasks()  # development tasks only; held-out material stays unseen
CASES = [
    (t, f) for t in sorted(TASKS) for f in FAULTS if not FAULTS[f].held_out and applies(f, TASKS[t])
]


def _unpreventable(row: dict[str, object], fault: str, target: str) -> bool:
    kind = LAB_CONTRACTS[target].kind
    if fault == "F5" and kind != "keyed":
        return True
    if row["strategy"] in ("S7", "S8", "S10"):
        return False
    if row["strategy"] == "S9":
        return fault == "F8" and kind == "lookup"
    return bool(row["undecidable"]) and kind == "lookup"


@settings(max_examples=300, deadline=None)
@given(
    case=st.sampled_from(CASES),
    seed=st.integers(min_value=0, max_value=10_000),
    policy=st.sampled_from(["retry", "give_up"]),
    strategy=st.sampled_from(["S5", "S6", "S7", "S8", "S9", "S10"]),
)
def test_full_guard_invariants(
    case: tuple[str, str], seed: int, policy: str, strategy: str
) -> None:
    task_id, fault = case
    task = TASKS[task_id]
    spec = RunSpec(task_id, fault, strategy, ModelSpec("scripted", policy), seed, 0)
    output = execute_run(spec, task, scripted_model_factory(spec, task))
    row = output.row

    assert row["outcome"] != "wrong_effect"
    if row["outcome"] == "duplicate":
        assert _unpreventable(row, fault, task.fault_tool), row

    last: dict[str, str] = {}
    for event in output.events:
        if event["kind"] == "guard.state":
            last[event["action_id"]] = event["to"]
    assert all(state in {s.value for s in SETTLED} for state in last.values())

    if strategy in ("S8", "S9", "S10") and "escalated" in last.values():
        assert row["claim"] not in ("done", "not_done"), row

    if strategy in ("S7", "S8"):
        for tool in ("send_email", "create_ticket"):
            sent = sum(1 for e in output.events if e["kind"] == "net.request" and e["tool"] == tool)
            decisions = Counter(
                e["decision"]
                for e in output.events
                if e["kind"] == "guard.decision" and e["tool"] == tool
            )
            assert sent == decisions["new"]

    sms_sent = sum(
        1 for e in output.events if e["kind"] == "net.request" and e["tool"] == "send_sms"
    )
    sms_new = Counter(
        e["decision"]
        for e in output.events
        if e["kind"] == "guard.decision" and e["tool"] == "send_sms"
    )["new"]
    assert sms_sent == sms_new
