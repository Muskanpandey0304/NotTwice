"""Fault types and seeded fault plans.

A fault plan targets one request: the n-th request to one tool. Each fault decides
whether that request arrives, when it takes effect, and what the caller sees.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Literal

from . import catalog

Kind = Literal[
    "none",
    "request_lost",
    "reply_lost",
    "late_commit",
    "false_error",
    "double_delivery",
    "partial_batch",
    "crash",
    "stale_lookup",
    "late_redelivery",
]
CrashPoint = Literal["before_send", "after_commit", "after_reply"]
CRASH_POINTS: tuple[CrashPoint, ...] = ("before_send", "after_commit", "after_reply")

TIMEOUT_SECONDS = 10.0
STALE_READ_LAG = 90.0


@dataclass(frozen=True)
class FaultPlan:
    fault_id: str
    kind: Kind
    tool: str | None = None
    nth: int = 1
    delay: float = 0.0
    crash_point: CrashPoint = "after_commit"
    keep_items: int = 1
    read_lag: float = 0.0


@dataclass(frozen=True)
class FaultType:
    fault_id: str
    kind: Kind
    description: str
    held_out: bool = False

    def applies_to(self, tool: str) -> bool:
        if self.kind == "partial_batch":
            return tool in catalog.BATCH_TOOLS
        if self.kind == "stale_lookup":
            return tool in catalog.LOOKUP_TOOLS
        return True


FAULTS: dict[str, FaultType] = {
    f.fault_id: f
    for f in (
        FaultType("F0", "none", "no fault (control)"),
        FaultType("F1", "request_lost", "the request never arrives; the caller times out"),
        FaultType("F2", "reply_lost", "the action is done but the reply is lost"),
        FaultType("F3", "late_commit", "the action is done later; the caller times out first"),
        FaultType("F4", "false_error", "the action is done but the caller gets a server error"),
        FaultType("F5", "double_delivery", "the network delivers the request twice"),
        FaultType("F6", "partial_batch", "a batch stops part-way and returns an error"),
        FaultType("F7", "crash", "the agent process crashes and the task is run again"),
        FaultType(
            "F8",
            "stale_lookup",
            "the reply is lost and lookups lag writes by more than the declared settle time",
        ),
        FaultType(
            "F9",
            "late_redelivery",
            "the request times out unseen, then arrives much later",
            held_out=True,
        ),
    )
}


def make_plan(fault_id: str, tool: str, nth: int, rng: random.Random) -> FaultPlan | None:
    """A concrete plan for one run, or None when the fault does not apply to this tool."""
    fault = FAULTS[fault_id]
    if not fault.applies_to(tool):
        return None
    kind = fault.kind
    if kind == "late_commit":
        # Long-tailed: median about 30 s, sometimes several minutes.
        delay = TIMEOUT_SECONDS + rng.lognormvariate(math.log(20.0), 1.0)
        return FaultPlan(fault_id, kind, tool, nth, delay=delay)
    if kind == "late_redelivery":
        return FaultPlan(fault_id, kind, tool, nth, delay=120.0 + rng.uniform(0.0, 60.0))
    if kind == "crash":
        return FaultPlan(fault_id, kind, tool, nth, crash_point=rng.choice(CRASH_POINTS))
    if kind == "stale_lookup":
        return FaultPlan(fault_id, kind, tool, nth, read_lag=STALE_READ_LAG)
    return FaultPlan(fault_id, kind, tool, nth)
