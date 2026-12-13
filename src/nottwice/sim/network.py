"""The simulated network between a caller and the shop, where faults happen."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from .clock import SimClock
from .faults import TIMEOUT_SECONDS, CrashPoint, FaultPlan
from .shop import Shop

LATENCY_SECONDS = 0.3

EventSink = Callable[[str, dict[str, Any]], None]


class CrashSignal(Exception):
    """The agent process crashed. The runner restarts the task with a fresh agent."""

    def __init__(self, point: CrashPoint) -> None:
        super().__init__(f"crash {point}")
        self.point = point


@dataclass(frozen=True)
class NetReply:
    """What the caller sees: ok, rejected (definitely not done), timeout or error."""

    status: Literal["ok", "rejected", "timeout", "error"]
    payload: dict[str, Any] = field(default_factory=dict)
    detail: str = ""


def _no_events(kind: str, data: dict[str, Any]) -> None:
    return None


class Network:
    def __init__(
        self,
        shop: Shop,
        clock: SimClock,
        plan: FaultPlan | None = None,
        log: EventSink = _no_events,
    ) -> None:
        self.shop = shop
        self.clock = clock
        self.plan = plan
        self.log = log
        self.fired = False
        self.crash_pending = False
        self._requests: Counter[str] = Counter()
        self._seq = 0

    def _take_fault(self, tool: str) -> FaultPlan | None:
        self._requests[tool] += 1
        plan = self.plan
        if plan is None or self.fired or plan.kind == "none" or plan.tool != tool:
            return None
        if self._requests[tool] != plan.nth:
            return None
        self.fired = True
        return plan

    def send(self, tool: str, args: Mapping[str, Any]) -> NetReply:
        self._seq += 1
        request_id = f"q{self._seq}"
        self.clock.sleep(LATENCY_SECONDS / 2)
        fault = self._take_fault(tool)
        kind = fault.kind if fault else "none"
        self.log(
            "net.request",
            {"request_id": request_id, "tool": tool, "args": dict(args), "fault": kind},
        )
        if fault is not None and kind == "crash" and fault.crash_point == "before_send":
            self.log("crash", {"point": "before_send", "request_id": request_id})
            raise CrashSignal("before_send")

        if kind == "request_lost":
            return self._timeout(request_id, "request lost")
        if fault is not None and kind == "late_redelivery":
            arrival = self.clock.now() + fault.delay
            self.clock.schedule(arrival, lambda: self._deliver_late(tool, args, request_id))
            return self._timeout(request_id, "request delayed in the network")

        delay = fault.delay if fault is not None and kind == "late_commit" else 0.0
        keep = fault.keep_items if fault is not None and kind == "partial_batch" else None
        response = self.shop.handle(tool, args, request_id, commit_delay=delay, fail_after=keep)
        self.log(
            "shop.response",
            {"request_id": request_id, "status": response.status, "detail": response.detail},
        )
        if kind == "double_delivery":
            second = self.shop.handle(tool, args, request_id + "-dup")
            self.log("shop.response", {"request_id": request_id + "-dup", "status": second.status})

        if fault is not None and kind == "crash" and fault.crash_point == "after_commit":
            self.log("crash", {"point": "after_commit", "request_id": request_id})
            raise CrashSignal("after_commit")
        if kind in ("reply_lost", "late_commit", "stale_lookup"):
            return self._timeout(request_id, "reply lost")
        if kind == "false_error":
            return self._reply(request_id, NetReply("error", detail="server error (500)"))
        if fault is not None and kind == "crash" and fault.crash_point == "after_reply":
            self.crash_pending = True

        if response.status == "ok":
            return self._reply(request_id, NetReply("ok", response.payload))
        if response.status == "rejected":
            return self._reply(request_id, NetReply("rejected", detail=response.detail))
        if response.status == "in_progress":
            return self._reply(request_id, NetReply("error", detail="in_progress (409)"))
        return self._reply(request_id, NetReply("error", detail=response.detail or "server error"))

    def _deliver_late(self, tool: str, args: Mapping[str, Any], request_id: str) -> None:
        response = self.shop.handle(tool, args, request_id + "-late")
        self.log(
            "shop.response",
            {"request_id": request_id + "-late", "status": response.status, "late": True},
        )

    def _timeout(self, request_id: str, why: str) -> NetReply:
        self.clock.sleep(TIMEOUT_SECONDS)
        reply = NetReply("timeout", detail=f"no reply within {TIMEOUT_SECONDS:.0f} seconds")
        self.log("net.reply", {"request_id": request_id, "status": "timeout", "why": why})
        return reply

    def _reply(self, request_id: str, reply: NetReply) -> NetReply:
        self.clock.sleep(LATENCY_SECONDS / 2)
        self.log(
            "net.reply", {"request_id": request_id, "status": reply.status, "detail": reply.detail}
        )
        return reply
